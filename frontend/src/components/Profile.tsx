import { homeKind, homeTiles } from "../lib/people";
import { abilities, idleText, initials, roleName } from "../lib/profile";
import type { CaseSummary, User } from "../types";

// Who is signed in, what they may do, and their work at a glance.
export function Profile({
  user,
  cases,
  idleSeconds,
  onHome,
  onSignOut,
}: {
  user: User;
  cases: CaseSummary[];
  idleSeconds: number;
  onHome: () => void;
  onSignOut: () => void;
}) {
  const { can, cannot } = abilities(user);
  const tiles = homeTiles(homeKind(user), cases);

  return (
    <div className="home profile">
      <header className="profile-head">
        <div className="avatar big" aria-hidden="true">
          {initials(user.name)}
        </div>
        <div>
          <p className="kicker">My profile</p>
          <h2>{user.name}</h2>
          <p className="summary">
            {roleName(user.role)} · signs in as <strong>{user.username}</strong>
          </p>
        </div>
        <button type="button" className="btn primary" onClick={onSignOut}>
          Sign out
        </button>
      </header>

      <section className="home-card">
        <div className="med-head">
          <h3>Your work right now</h3>
          <button type="button" className="btn quiet" onClick={onHome}>
            Go to Home
          </button>
        </div>
        <div className="home-tiles still">
          {tiles.map((tile) => (
            <div key={tile.id} className={tile.mine ? "mine" : ""}>
              <strong>{tile.cases.length}</strong>
              <span>{tile.label}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="home-card">
        <h3>What you can do</h3>
        <p className="findings-note">
          Set by your role. The server checks it on every action, whichever screen you are on.
        </p>
        <ul className="abilities">
          {can.map((line) => (
            <li key={line} className="yes">
              {line}
            </li>
          ))}
          {cannot.map((line) => (
            <li key={line} className="no">
              Not for your role: {line.charAt(0).toLowerCase() + line.slice(1)}
            </li>
          ))}
        </ul>
      </section>

      <section className="home-card">
        <h3>Staying signed in</h3>
        <p className="profile-note">
          You are signed out after {idleText(idleSeconds)} without activity, and nothing of a
          packet stays on the screen. Sign out yourself when you step away from a shared
          computer.
        </p>
      </section>
    </div>
  );
}
