/**
 * MiG's head - the dashboard's heartbeat, drawn, not fetched.
 *
 * No image, no icon font, no external asset: one inline SVG whose eyes
 * take their colour from the state and whose blink is a CSS animation.
 * That way the head cannot show a stale picture of a live engine, and
 * nothing loads from the network to tell you whether the process is up.
 *
 * The state is passed in from `/api/mig/heartbeat`, which derives it from
 * the scanner's real last-scan timestamp:
 *
 *   green, blinking  the last scan is under three minutes old
 *   amber, still     entries are paused
 *   red, still       no scan for three minutes, or the engine is down
 *
 * The caption is the server's caption, not one built here. If this
 * component ever disagreed with the API about the age of the last scan,
 * the API would be right and the face would be lying.
 */

const STATES = {
  green: { className: 'green', label: 'alive' },
  amber: { className: 'amber', label: 'paused' },
  red: { className: 'red', label: 'off' },
};

export default function MiGHead({ heartbeat, onClick }) {
  const state = STATES[heartbeat?.state] || STATES.red;
  const blinking = Boolean(heartbeat?.blinking);

  const caption = heartbeat?.caption || 'MiG - OFF';
  const reason = heartbeat?.reason || 'no heartbeat yet';

  return (
    <button
      type="button"
      className={`mig-head ${state.className}${blinking ? ' blink' : ''}`}
      title={reason}
      onClick={onClick}
      aria-label={caption}
    >
      <svg viewBox="0 0 40 40" role="img" aria-hidden="true">
        {/* Antenna: a live thing, not a status light. */}
        <line x1="20" y1="3" x2="20" y2="8" className="mig-stroke" />
        <circle cx="20" cy="2.5" r="1.6" className="mig-antenna" />

        {/* Head */}
        <rect
          x="5.5" y="8" width="29" height="24" rx="9"
          className="mig-shell"
        />

        {/* Eyes. These are what blink. */}
        <g className="mig-eyes">
          <circle cx="14.2" cy="18.5" r="3" className="mig-eye" />
          <circle cx="25.8" cy="18.5" r="3" className="mig-eye" />
        </g>

        {/* A neutral mouth. It does not smile at a losing day. */}
        <line x1="14.5" y1="26.5" x2="25.5" y2="26.5" className="mig-mouth" />
      </svg>

      <span className="mig-caption">{caption}</span>
    </button>
  );
}
