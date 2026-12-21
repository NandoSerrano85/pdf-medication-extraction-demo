import type { NameCheck } from "../types";

interface Props {
  check: NameCheck;
  canReview: boolean;
  busy: boolean;
  onUse: (name: string) => void;
}

// The names a reviewer may switch to with one click: similar names the dose
// does not rule out. None once a person has settled the name.
export function offered(check: NameCheck): string[] {
  if (check.settled || check.level === "ok") return [];
  return check.candidates.filter((item) => item.dose !== "outside").map((item) => item.name);
}

export function doseWords(dose: "fits" | "outside" | "unknown"): string {
  if (dose === "fits") return "dose fits";
  if (dose === "outside") return "dose does not fit";
  return "no dose range on file";
}

export function NameCheckBox({ check, canReview, busy, onUse }: Props) {
  const names = offered(check);
  // A name a person has settled, or one with nothing to say, stays quiet.
  if (check.settled && check.level !== "warn") return null;
  const tone = check.settled ? "ok" : check.level;
  return (
    <div className={`name-check ${tone}`}>
      <span className="name-check-title">
        {tone === "warn" ? "Check this name" : tone === "look" ? "Similar name" : "Name check"}
      </span>{" "}
      {check.message}
      {check.candidates.length > 0 ? (
        <ul>
          {check.candidates.map((item) => (
            <li key={item.name}>
              <span>
                <strong>{item.name}</strong>, {doseWords(item.dose)}
              </span>
              {canReview && names.includes(item.name) ? (
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={() => onUse(item.name)}
                >
                  Use {item.name}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
