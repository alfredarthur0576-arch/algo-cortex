//+------------------------------------------------------------------+
//|                                          GoldSessionBreakout.mq5  |
//|                          Session Breakout EA for XAU/USD (MQL5)   |
//+------------------------------------------------------------------+
//|  STRUCTURE                                                      |
//|    No martingale, no grid, no hedging. Every position is an      |
//|    independent breakout with its own hard SL and TP, both sent   |
//|    with the order.                                               |
//|                                                                  |
//|    Session range is measured from completed M15 bars only, so    |
//|    the range cannot be defined by a bar that is still moving.    |
//|                                                                  |
//|    All orders go through CTrade with a magic number, so this EA   |
//|    never touches another EA's or a manual trade's position.      |
//|                                                                  |
//|  NOTE ON "add more positions to make more profits"               |
//|    Implemented as pyramiding on NEW breakouts only. A position is |
//|    never added to when it is losing, and never averaged down.    |
//|    If that is what you wanted, it is a grid, and you asked for   |
//|    no grid - so this is the version consistent with your spec.   |
//|                                                                  |
//|  EXPECTANCY                                                     |
//|    Not claimed. A 1:2.5 target on an M15 breakout is plausible   |
//|    but unproven; treat the Strategy Tester output as the only    |
//|    evidence, and check it out of sample too.                    |
//+------------------------------------------------------------------+
#property copyright "Gold Session Breakout"
#property version   "1.00"
#property strict

#include <Trade\Trade.mqh>
#include <Trade\PositionInfo.mqh>

//--- account / cent simulation
input group                   "=== ACCOUNT SIMULATION ==="
input bool   Use_Cent_Simulation = false;  // Simulate the risk of a small balance
input double Simulated_Balance   = 20.0;   // The small balance being simulated

//--- session definition (BROKER server time)
input group                   "=== SESSIONS (broker server time) ==="
input bool   Use_London        = true;             // Trade the London break
input bool   Use_NY            = true;             // Trade the New York break
input string London_Range      = "07:00-08:00";    // Pre-London consolidation
input string London_Trade      = "08:00-11:00";    // London breakout window
input string NY_Range          = "13:00-14:00";    // Pre-NY consolidation
input string NY_Trade          = "14:00-17:00";    // NY breakout window
input int    Close_Before_Weekend_Hour = 20;        // Flat everything at this hour Friday

//--- risk
input group                   "=== RISK ==="
input double Max_Lots          = 0.20;    // Hard lot ceiling
input double Fixed_Lots        = 0.01;    // Lot size when Risk_Percent is 0
input double Risk_Percent      = 0.0;     // Percent of equity per trade. 0 = use Fixed_Lots
input double ATR_SL_Multiplier = 1.50;    // Stop = this x M15 ATR
input double RR_Ratio          = 2.50;    // Take profit as a multiple of risk
input double BE_Trigger_ATR    = 1.00;    // Move SL to break-even after this x ATR in profit
input int    Max_Positions     = 7;       // Never exceed this
input int    Max_Pending_Per_Session = 2; // Breakout orders armed at once
input double Max_Daily_Loss_Pct = 3.0;     // Stop the day at this percent down
input int    Max_Trades_Per_Day = 20;

//--- entry filters
input group                   "=== ENTRY FILTERS ==="
input double Min_Volume_Multiple = 1.20;  // Breakout volume must be this x its average
input double Min_ATR_Expansion   = 1.10;  // Breakout ATR must be this x its average
input int    Buffer_Points       = 30;    // Distance beyond the range for the stop order
input int    Min_Range_Pips      = 40;    // Reject a range tighter than this
input int    Max_Range_Pips      = 800;   // Reject a range wider than this

//--- session hygiene
input group                   "=== CLEANUP ==="
input bool   Close_Positions_At_Session_End = true;
input bool   Close_Positions_Before_Weekend = true;

//--- trade server
input group                   "=== SERVER ==="
input ulong  Magic_Number = 20261010;

//--- globals
CTrade        trade;
CPositionInfo posInfo;

string   g_symbol    = "";
double   g_point     = 0.0;
int      g_digits    = 0;
double   g_pipValue  = 0.0;

double   g_rangeHigh = 0.0;
double   g_rangeLow  = 0.0;
bool     g_rangeReady= false;
int      g_rangeDay  = -1;
string   g_sessionTag= "";
int      g_pendingSent = 0;

double   g_dayStartEquity = 0.0;
int      g_day         = -1;
int      g_tradesToday = 0;

// The enforced lot ceiling. Inputs are constants in MQL5, so the
// value the user typed is kept separately from the value obeyed.
double   g_maxLots     = 0.20;

//+------------------------------------------------------------------+
//| Small helpers                                                    |
//|                                                                  |
//| Built from TimeToStruct rather than TimeHour/TimeMinute/DayOfWeek|
//| directly. Those wrappers exist but take an explicit datetime and |
//| the one-line form below did not survive the compiler; TimeToStruct|
//| is also already used elsewhere in this file, so one mechanism    |
//| throughout is one fewer thing to get wrong.                     |
//+------------------------------------------------------------------+
void ServerNow(MqlDateTime &dt)
{
   TimeToStruct(TimeCurrent(), dt);
}

int  HourNow()
{
   MqlDateTime dt;
   ServerNow(dt);
   return dt.hour;
}

int  MinNow()
{
   MqlDateTime dt;
   ServerNow(dt);
   return dt.min;
}

int  DayOfYearNow()
{
   MqlDateTime dt;
   ServerNow(dt);
   return dt.day_of_year;
}

int  DayOfWeekNow()
{
   MqlDateTime dt;
   ServerNow(dt);
   return dt.day_of_week;
}

bool IsFriday()
{
   return (DayOfWeekNow() == 5);
}

bool IsWeekend()
{
   int d = DayOfWeekNow();
   return (d == 0 || d == 6);
}

//+------------------------------------------------------------------+
//| Is the terminal actually allowed to trade?                       |
//|                                                                  |
//| MQL5 has no IsTradeAllowed(). The two flags that matter are     |
//| whether the terminal permits automated trading at all, and      |
//| whether this EA is permitted to trade it. Both are checked,     |
//| because a green smiley with a red button is still a refusal.    |
//+------------------------------------------------------------------+
bool TradingPermitted()
{
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED))     return false;
   if(!MQLInfoInteger(MQL_TRADE_ALLOWED))              return false;
   if(!AccountInfoInteger(ACCOUNT_TRADE_EXPERT))       return false;

   return true;
}

//+------------------------------------------------------------------+
//| Pip size, derived from the broker tick rather than assumed        |
//+------------------------------------------------------------------+
double PipSize()
{
   double raw = SymbolInfoDouble(g_symbol, SYMBOL_TRADE_TICK_SIZE);

   if(raw <= 0.0) raw = 0.01;

   return raw;
}

//+------------------------------------------------------------------+
//| Value of one pip for one lot, in account currency                |
//+------------------------------------------------------------------+
double PipValuePerLot()
{
   double tickSize  = SymbolInfoDouble(g_symbol, SYMBOL_TRADE_TICK_SIZE);
   double tickValue = SymbolInfoDouble(g_symbol, SYMBOL_TRADE_TICK_VALUE);

   if(tickSize <= 0.0 || tickValue <= 0.0) return 0.0;

   return tickValue * (PipSize() / tickSize);
}

//+------------------------------------------------------------------+
//| Parse "HH:MM-HH:MM" into minutes from midnight                    |
//+------------------------------------------------------------------+
bool ParseWindow(const string s, int &fromMin, int &toMin)
{
   string parts[];

   if(StringSplit(s, '-', parts) != 2) return false;

   string a[], b[];

   if(StringSplit(parts[0], ':', a) != 2) return false;
   if(StringSplit(parts[1], ':', b) != 2) return false;

   fromMin = (int)StringToInteger(a[0]) * 60 + (int)StringToInteger(a[1]);
   toMin   = (int)StringToInteger(b[0]) * 60 + (int)StringToInteger(b[1]);

   return (fromMin >= 0 && fromMin < 1440 && toMin > fromMin && toMin <= 1440);
}

//+------------------------------------------------------------------+
//| Effective balance used for risk                                   |
//+------------------------------------------------------------------+
double EffectiveBalance()
{
   if(Use_Cent_Simulation) return Simulated_Balance;

   return AccountInfoDouble(ACCOUNT_BALANCE);
}

//+------------------------------------------------------------------+
//| Lot normalisation                                                |
//+------------------------------------------------------------------+
double NormalizeLots(double lots)
{
   double lo = SymbolInfoDouble(g_symbol, SYMBOL_VOLUME_MIN);
   double hi = SymbolInfoDouble(g_symbol, SYMBOL_VOLUME_MAX);
   double st = SymbolInfoDouble(g_symbol, SYMBOL_VOLUME_STEP);

   if(st <= 0.0) st = 0.01;
   if(lo <= 0.0) lo = 0.01;

   lots = MathMin(lots, g_maxLots);
   lots = MathMin(lots, hi);
   lots = MathMax(lots, lo);

   // Round DOWN to the step. Rounding up would quietly exceed both the
   // broker increment and the user's own ceiling.
   lots = MathFloor(lots / st) * st;

   return NormalizeDouble(lots, 2);
}

//+------------------------------------------------------------------+
//| Margin reality check                                             |
//|                                                                  |
//| In cent simulation the question is "what if this account held    |
//| Simulated_Balance", so the affordability test must run against    |
//| THAT figure. Comparing against the real free margin would answer |
//| a different question - it would report the lot as affordable here |
//| on a large demo balance, which is precisely the thing the       |
//| simulation exists to find out.                                   |
//+------------------------------------------------------------------+
bool CanAfford(double lots, double stopDistance)
{
   double margin = 0.0;

   if(!OrderCalcMargin(ORDER_TYPE_BUY, g_symbol, lots,
                       SymbolInfoDouble(g_symbol, SYMBOL_ASK), margin))
   {
      PrintFormat("REFUSED: margin could not be calculated for %s.",
                  g_symbol);
      return false;
   }

   double budget = AccountInfoDouble(ACCOUNT_MARGIN_FREE);
   string basis  = "free margin";

   if(Use_Cent_Simulation)
   {
      budget = EffectiveBalance();
      basis  = "simulated balance";
   }

   if(margin <= budget) return true;

   double riskMoney = (stopDistance / PipSize()) * PipValuePerLot() * lots;

   PrintFormat("REFUSED: %.2f lots needs %.2f %s of margin; %s is %.2f.",
               lots, margin, AccountInfoString(ACCOUNT_CURRENCY),
               basis, budget);

   PrintFormat("        At a %.1f pip stop that is %.2f of risk, "
               "%.1f percent of a %.2f balance. The lot ceiling is the "
               "binding constraint here, not the strategy.",
               stopDistance / PipSize(), riskMoney,
               (budget > 0.0 ? riskMoney / budget * 100.0 : 0.0), budget);

   return false;
}

//+------------------------------------------------------------------+
//| Day rollover                                                     |
//+------------------------------------------------------------------+
void RollDayIfNeeded()
{
   int today = DayOfYearNow();

   if(today != g_day)
   {
      g_day           = today;
      g_dayStartEquity= AccountInfoDouble(ACCOUNT_EQUITY);
      g_tradesToday   = 0;
      g_rangeReady    = false;
      g_pendingSent   = 0;
      g_sessionTag    = "";
   }
}

bool DailyLossBreached()
{
   if(Max_Daily_Loss_Pct <= 0.0) return false;

   double equity = AccountInfoDouble(ACCOUNT_EQUITY);

   if(g_dayStartEquity <= 0.0)
   {
      g_dayStartEquity = equity;
      return false;
   }

   double drop = ((g_dayStartEquity - equity) / g_dayStartEquity) * 100.0;

   return (drop >= Max_Daily_Loss_Pct);
}

bool TradeAllowed()
{
   if(g_tradesToday >= Max_Trades_Per_Day) return false;
   if(DailyLossBreached())                    return false;

   return true;
}

//+------------------------------------------------------------------+
//| Position and order bookkeeping                                   |
//+------------------------------------------------------------------+
int CountMyPositions(const int direction)
{
   int n = 0;

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(!posInfo.SelectByIndex(i))      continue;
      if(posInfo.Magic() != Magic_Number) continue;

      if(direction == 0 || posInfo.PositionType() == direction) n++;
   }

   return n;
}

int CountMyPending()
{
   int n = 0;

   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);

      if(ticket == 0) continue;
      if(OrderGetInteger(ORDER_MAGIC) != Magic_Number) continue;

      n++;
   }

   return n;
}

void DeleteMyPending()
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);

      if(ticket == 0) continue;
      if(OrderGetInteger(ORDER_MAGIC) != Magic_Number) continue;

      trade.OrderDelete(ticket);
   }
}

void CloseMyPositions(const string reason)
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(!posInfo.SelectByIndex(i))      continue;
      if(posInfo.Magic() != Magic_Number) continue;

      // This build declares PositionClose(ticket, deviation) with no
      // default for the deviation, so it has to be passed. Passing a
      // string second argument would select the (symbol, deviation)
      // overload instead and read the ticket as a symbol name.
      trade.PositionClose(posInfo.Ticket(), (ulong)ULONG_MAX);
   }
}

//+------------------------------------------------------------------+
//| Build the session range from COMPLETED bars only                  |
//|                                                                  |
//| An unclosed bar can still make a new high or low, so a range    |
//| built from it is a number that will change after the fact.       |
//+------------------------------------------------------------------+
bool BuildRange(const int fromMin, const int toMin)
{
   double hi = 0.0, lo = 0.0;
   bool   found = false;
   int    counted = 0;

   int totalBars = Bars(g_symbol, PERIOD_M15);

   if(totalBars < 60)
   {
      Print("Not enough M15 history to build a range.");
      return false;
   }

   int maxLook = MathMin(totalBars, 400);

   for(int shift = 1; shift < maxLook; shift++)
   {
      datetime t = iTime(g_symbol, PERIOD_M15, shift);

      if(t == 0) break;

      MqlDateTime dt;
      TimeToStruct(t, dt);

      int minutes = dt.hour * 60 + dt.min;

      if(minutes < fromMin || minutes >= toMin) continue;

      double bh = iHigh(g_symbol, PERIOD_M15, shift);
      double bl = iLow(g_symbol, PERIOD_M15, shift);

      if(bh <= 0.0 || bl <= 0.0) continue;

      if(!found) { hi = bh; lo = bl; found = true; }
      else       { if(bh > hi) hi = bh; if(bl < lo) lo = bl; }

      counted++;
   }

   if(!found || counted < 3)
   {
      PrintFormat("Range for %s could not be built (%d bars in window).",
                  g_sessionTag, counted);
      return false;
   }

   double rangePips = (hi - lo) / PipSize();

   if(rangePips < Min_Range_Pips || rangePips > Max_Range_Pips)
   {
      PrintFormat("Range %.1f pips is outside the %.0f to %.0f filter; "
                  "session skipped.", rangePips,
                  (double)Min_Range_Pips, (double)Max_Range_Pips);
      return false;
   }

   g_rangeHigh  = hi;
   g_rangeLow   = lo;
   g_rangeReady = true;

   PrintFormat("%s range: %.5f - %.5f  (%.1f pips from %d bars)",
               g_sessionTag, lo, hi, rangePips, counted);

   return true;
}

//+------------------------------------------------------------------+
//| Volume or ATR expansion filter                                   |
//+------------------------------------------------------------------+
bool ExpansionConfirmed(const int lookback)
{
   int n = MathMax(lookback, 5);

   double sumV = 0.0, sumA = 0.0;
   int    used = 0;

   for(int i = 2; i < n + 2; i++)
   {
      // iVolume returns long; iATR returns double. The casts make the
      // types explicit rather than relying on an implicit widening.
      double v = (double)iVolume(g_symbol, PERIOD_M15, i);
      double a = iATR(g_symbol, PERIOD_M15, i);

      if(v <= 0.0 || a <= 0.0) continue;

      sumV += v;
      sumA += a;
      used++;
   }

   if(used < 3) return true;

   double avgV = sumV / used;
   double avgA = sumA / used;

   double lastV = (double)iVolume(g_symbol, PERIOD_M15, 1);
   double lastA = iATR(g_symbol, PERIOD_M15, 1);

   if(lastV <= 0.0 || lastA <= 0.0 || avgV <= 0.0 || avgA <= 0.0)
      return true;

   bool volumeOK = (lastV >= avgV * Min_Volume_Multiple);
   bool atrOK    = (lastA >= avgA * Min_ATR_Expansion);

   // The specification is volume OR ATR, so either one confirms.
   if(!volumeOK && !atrOK)
   {
      PrintFormat("Breakout bar rejected: volume %.0f vs avg %.0f "
                  "(need %.2fx), ATR %.5f vs avg %.5f (need %.2fx).",
                  lastV, avgV, Min_Volume_Multiple,
                  lastA, avgA, Min_ATR_Expansion);
      return false;
   }

   PrintFormat("Expansion confirmed: volume %.0f/%.0f (%.2fx), "
               "ATR %.5f/%.5f (%.2fx).",
               lastV, avgV, lastV / avgV, lastA, avgA, lastA / avgA);

   return true;
}

//+------------------------------------------------------------------+
//| Lot sizing from risk                                            |
//+------------------------------------------------------------------+
double LotsForRisk(const double stopDistance)
{
   double lots = Fixed_Lots;

   if(Risk_Percent > 0.0)
   {
      double equity = EffectiveBalance();
      double risk   = equity * Risk_Percent / 100.0;
      double pv     = PipValuePerLot();
      double pips   = stopDistance / PipSize();

      if(pv > 0.0 && pips > 0.0) lots = risk / (pips * pv);
   }

   return NormalizeLots(lots);
}

//+------------------------------------------------------------------+
//| Break-even engine                                                |
//|                                                                  |
//| Once a trade is BE_Trigger_ATR in profit, the stop moves to entry |
//| plus the spread for a BUY and entry MINUS the spread for a SELL. |
//| The sell case is the one usually written wrong: adding a positive|
//| spread to a short's stop pushes it further from entry, which is   |
//| not a break-even at all.                                        |
//+------------------------------------------------------------------+
void ManageOpenPositions()
{
   double atr = iATR(g_symbol, PERIOD_M15, 1);

   if(atr <= 0.0) return;

   double triggerDistance = BE_Trigger_ATR * atr;

   double spread = SymbolInfoDouble(g_symbol, SYMBOL_ASK)
                 - SymbolInfoDouble(g_symbol, SYMBOL_BID);

   if(spread <= 0.0) spread = PipSize();

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(!posInfo.SelectByIndex(i))      continue;
      if(posInfo.Magic() != Magic_Number) continue;

      ulong  ticket = posInfo.Ticket();
      double entry  = posInfo.PriceOpen();
      double sl     = posInfo.StopLoss();
      double tp     = posInfo.TakeProfit();
      double price  = posInfo.PriceCurrent();

      double moved = 0.0;

      if(posInfo.PositionType() == POSITION_TYPE_BUY)
      {
         if((price - entry) < triggerDistance) continue;

         moved = NormalizeDouble(entry + spread, g_digits);

         if(moved <= sl) continue;
      }
      else
      {
         if((entry - price) < triggerDistance) continue;

         moved = NormalizeDouble(entry - spread, g_digits);

         if(sl > 0.0 && moved >= sl) continue;
      }

      if(trade.PositionModify(ticket, moved, tp))
      {
         PrintFormat("Break-even set on #%I64u: SL to %.*f",
                     ticket, g_digits, moved);
      }
      else
      {
         PrintFormat("Break-even FAILED on #%I64u: retcode %d %s",
                     ticket, trade.ResultRetcode(),
                     trade.ResultRetcodeDescription());
      }
   }
}

//+------------------------------------------------------------------+
//| Arm the breakout orders                                          |
//+------------------------------------------------------------------+
void ArmBreakoutOrders()
{
   if(!g_rangeReady)                             return;
   if(g_pendingSent > 0)                         return;
   if(!TradeAllowed())                           return;
   if(CountMyPositions(0) >= Max_Positions)       return;

   double atr = iATR(g_symbol, PERIOD_M15, 1);

   if(atr <= 0.0)
   {
      Print("ATR unavailable; session not armed.");
      return;
   }

   if(!ExpansionConfirmed(20)) return;

   double stopDistance = ATR_SL_Multiplier * atr;
   double buffer       = Buffer_Points * g_point;

   double buyStopPrice  = g_rangeHigh + buffer;
   double sellStopPrice = g_rangeLow  - buffer;

   double lots = LotsForRisk(stopDistance);

   if(lots <= 0.0) return;

   double ask = SymbolInfoDouble(g_symbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(g_symbol, SYMBOL_BID);

   double tpDistance = stopDistance * RR_Ratio;

   string note = StringFormat("SLx%.2f RR%.1f lots%.2f",
                              ATR_SL_Multiplier, RR_Ratio, lots);

   if(buyStopPrice > ask)
   {
      double sl = NormalizeDouble(buyStopPrice - stopDistance, g_digits);
      double tp = NormalizeDouble(buyStopPrice + tpDistance,   g_digits);

      if(CanAfford(lots, stopDistance))
      {
         // Argument order for THIS build's Trade.mqh is
         //     BuyStop(volume, price, symbol, sl, tp, ...)
         // not the (symbol, volume, price, ...) shown in most
         // documentation. Passing the symbol first sent a string
         // where the volume belongs. Verified against
         // MQL5\Include\Trade\Trade.mqh line 864.
         if(trade.BuyStop(lots, buyStopPrice, g_symbol, sl, tp,
                          (ENUM_ORDER_TYPE_TIME)ORDER_TIME_GTC,
                          (datetime)0, note))
         {
            PrintFormat("BUY STOP armed %.5f  SL %.5f  TP %.5f  lots %.2f",
                        buyStopPrice, sl, tp, lots);
            g_pendingSent++;
         }
         else
         {
            PrintFormat("BuyStop failed: %d %s", trade.ResultRetcode(),
                        trade.ResultRetcodeDescription());
         }
      }
   }

   if(sellStopPrice < bid && g_pendingSent < Max_Pending_Per_Session)
   {
      double sl = NormalizeDouble(sellStopPrice + stopDistance, g_digits);
      double tp = NormalizeDouble(sellStopPrice - tpDistance,   g_digits);

      if(CanAfford(lots, stopDistance))
      {
         // Same order as BuyStop: volume, price, symbol.
         if(trade.SellStop(lots, sellStopPrice, g_symbol, sl, tp,
                           (ENUM_ORDER_TYPE_TIME)ORDER_TIME_GTC,
                           (datetime)0, note))
         {
            PrintFormat("SELL STOP armed %.5f  SL %.5f  TP %.5f  lots %.2f",
                        sellStopPrice, sl, tp, lots);
            g_pendingSent++;
         }
         else
         {
            PrintFormat("SellStop failed: %d %s", trade.ResultRetcode(),
                        trade.ResultRetcodeDescription());
         }
      }
   }

   if(g_pendingSent > 0) g_rangeReady = false;
}

//+------------------------------------------------------------------+
//| New bar: session detection and arming                            |
//+------------------------------------------------------------------+
void OnNewBar()
{
   RollDayIfNeeded();

   if(IsWeekend()) return;

   int nowMin = HourNow() * 60 + MinNow();

   int rFrom = 0, rTo = 0, tFrom = 0, tTo = 0;
   string tag = "";

   bool londonOK = Use_London
                   && ParseWindow(London_Range, rFrom, rTo)
                   && ParseWindow(London_Trade, tFrom, tTo);

   bool nyOK = false;

   if(!londonOK)
   {
      nyOK = Use_NY
             && ParseWindow(NY_Range, rFrom, rTo)
             && ParseWindow(NY_Trade, tFrom, tTo);
   }

   if(londonOK && nowMin >= tFrom && nowMin < tTo)      tag = "LONDON";
   else if(nyOK && nowMin >= tFrom && nowMin < tTo)     tag = "NEW YORK";

   if(tag == "") return;

   if(g_sessionTag != tag)
   {
      g_sessionTag = tag;

      if(BuildRange(rFrom, rTo)) g_rangeDay = DayOfYearNow();
      else                       g_rangeReady = false;
   }

   if(g_rangeReady) ArmBreakoutOrders();
}

//+------------------------------------------------------------------+
//| Session cleanup                                                  |
//+------------------------------------------------------------------+
void SessionCleanup()
{
   int nowMin = HourNow() * 60 + MinNow();

   int f1 = 0, t1 = 0, f2 = 0, t2 = 0;
   bool inWindow = false;

   if(Use_London && ParseWindow(London_Trade, f1, t1)
                   && nowMin >= f1 && nowMin < t1) inWindow = true;

   if(Use_NY && ParseWindow(NY_Trade, f2, t2)
               && nowMin >= f2 && nowMin < t2) inWindow = true;

   if(!inWindow && g_pendingSent > 0)
   {
      if(Close_Positions_At_Session_End) DeleteMyPending();

      Print("Session window closed. Unfilled orders removed.");

      g_pendingSent = 0;
      g_rangeReady  = false;
      g_sessionTag  = "";
   }

   if(Close_Positions_Before_Weekend && IsFriday()
      && HourNow() >= Close_Before_Weekend_Hour)
   {
      if(CountMyPending()   > 0) DeleteMyPending();
      if(CountMyPositions(0) > 0)
      {
         Print("Friday " + IntegerToString(Close_Before_Weekend_Hour)
               + ":00 - flattening before the weekend close.");
         CloseMyPositions("WEEKEND");
      }
   }
}

//+------------------------------------------------------------------+
//| Initialisation                                                   |
//+------------------------------------------------------------------+
int OnInit()
{
   g_symbol = _Symbol;

   if(!SymbolSelect(g_symbol, true))
   {
      PrintFormat("Cannot select %s.", g_symbol);
      return INIT_FAILED;
   }

   g_point    = SymbolInfoDouble(g_symbol, SYMBOL_POINT);
   // SYMBOL_DIGITS is an ENUM_SYMBOL_INFO_INTEGER, not a double.
   // Reading it with SymbolInfoDouble is a type mismatch the compiler
   // rejects, and the cast would not have helped.
   g_digits   = (int)SymbolInfoInteger(g_symbol, SYMBOL_DIGITS);
   g_pipValue = PipValuePerLot();

   if(g_point <= 0.0 || g_pipValue <= 0.0)
   {
      Print("Cannot read tick size or tick value from the symbol.");
      return INIT_FAILED;
   }

   trade.SetExpertMagicNumber(Magic_Number);
   trade.SetDeviationInPoints(20);
   trade.SetTypeFillingBySymbol(g_symbol);

   int a = 0, b = 0;

   if(Use_London && (!ParseWindow(London_Range, a, b)
                     || !ParseWindow(London_Trade, a, b)))
   {
      Print("London windows are malformed. Expected HH:MM-HH:MM.");
      return INIT_PARAMETERS_INCORRECT;
   }

   if(Use_NY && (!ParseWindow(NY_Range, a, b)
                 || !ParseWindow(NY_Trade, a, b)))
   {
      Print("New York windows are malformed. Expected HH:MM-HH:MM.");
      return INIT_PARAMETERS_INCORRECT;
   }

   // An `input` is a constant in MQL5 and cannot be assigned to, so
   // the enforced ceiling lives in a runtime copy. Editing the input
   // upward still works; it is simply clamped rather than obeyed.
   g_maxLots = Max_Lots;

   if(g_maxLots > 0.20)
   {
      Print("Max_Lots is capped at 0.20 by specification.");
      g_maxLots = 0.20;
   }

   if(g_maxLots <= 0.0)
   {
      Print("Max_Lots must be greater than zero.");
      return INIT_PARAMETERS_INCORRECT;
   }

   if(RR_Ratio <= 0.0 || ATR_SL_Multiplier <= 0.0)
   {
      Print("ATR_SL_Multiplier and RR_Ratio must both be positive.");
      return INIT_PARAMETERS_INCORRECT;
   }

   if(Simulated_Balance <= 0.0)
   {
      Print("Simulated_Balance must be greater than zero.");
      return INIT_PARAMETERS_INCORRECT;
   }

   RollDayIfNeeded();
   g_dayStartEquity = AccountInfoDouble(ACCOUNT_EQUITY);

   PrintFormat("Gold Session Breakout initialised on %s", g_symbol);
   PrintFormat("  pip size %.5f, pip value %.2f per lot, digits %d",
               PipSize(), g_pipValue, g_digits);

   string simNote = (Use_Cent_Simulation ? " (simulation)" : "");

   PrintFormat("  real balance %.2f, effective balance for risk %.2f%s",
               AccountInfoDouble(ACCOUNT_BALANCE),
               EffectiveBalance(),
               simNote);

   double probeAtr = iATR(g_symbol, PERIOD_M15, 1);

   if(probeAtr > 0.0)
   {
      double stopD   = probeAtr * ATR_SL_Multiplier;
      double riskFix = (stopD / PipSize()) * g_pipValue * Fixed_Lots;
      double riskCap = (stopD / PipSize()) * g_pipValue * g_maxLots;

      PrintFormat("  M15 ATR %.5f -> stop %.5f (%.1f pips)", probeAtr, stopD,
                  stopD / PipSize());
      PrintFormat("  risk per trade at %.2f lots: %.2f",
                  Fixed_Lots, riskFix);
      PrintFormat("  risk per trade at the %.2f ceiling: %.2f",
                  g_maxLots, riskCap);

      double margin = 0.0;

      if(OrderCalcMargin(ORDER_TYPE_BUY, g_symbol, g_maxLots,
                         SymbolInfoDouble(g_symbol, SYMBOL_ASK), margin))
      {
         PrintFormat("  margin for the %.2f ceiling is %.2f %s; "
                     "CanAfford reports whether the account clears it.",
                     g_maxLots, margin, AccountInfoString(ACCOUNT_CURRENCY));
      }
   }

   EventSetTimer(30);

   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();

   PrintFormat("Gold Session Breakout removed. Reason %d. Open positions "
               "are left alone on purpose: stopping trading and closing "
               "everything are different instructions.", reason);
}

//+------------------------------------------------------------------+
//| Tick                                                             |
//+------------------------------------------------------------------+
void OnTick()
{
   RollDayIfNeeded();

   ManageOpenPositions();

   static datetime lastBar = 0;

   datetime thisBar = iTime(g_symbol, PERIOD_M15, 0);

   if(thisBar != lastBar)
   {
      lastBar = thisBar;
      OnNewBar();
   }

   if(!TradingPermitted())
   {
      static datetime lastWarn = 0;

      if(TimeCurrent() - lastWarn > 60)
      {
         lastWarn = TimeCurrent();
         Print("Terminal auto-trading is off. Nothing can be placed.");
      }
   }
}

//+------------------------------------------------------------------+
//| Timer: session cleanup                                           |
//+------------------------------------------------------------------+
void OnTimer()
{
   SessionCleanup();
}
//+------------------------------------------------------------------+
