import { useEffect, useRef, useState } from "react";
import { initials, roleName } from "../lib/profile";
import type { User } from "../types";

// The round button with the person's initials, in the same corner on every
// screen. It opens a short menu: who is signed in, their profile, a form to
// change their own password, sign out.
export function UserMenu({
  user,
  onProfile,
  onPassword,
  onRecovery,
  onSignOut,
}: {
  user: User;
  onProfile: () => void;
  onPassword?: () => void;
  onRecovery?: () => void;
  onSignOut: () => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("pointerdown", outside);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("pointerdown", outside);
      window.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div className="user-menu" ref={box}>
      <button
        type="button"
        className="avatar"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Account menu for ${user.name}, ${roleName(user.role)}`}
        data-tip={open ? undefined : `${user.name}, ${roleName(user.role)}. Signed in as you: this name signs every change you make.`}
        onClick={() => setOpen((value) => !value)}
      >
        {initials(user.name)}
      </button>
      {open ? (
        <div className="menu" role="menu">
          <div className="who">
            <strong>{user.name}</strong>
            <span>{roleName(user.role)}</span>
          </div>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onProfile();
            }}
          >
            My profile
          </button>
          {onPassword ? (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onPassword();
              }}
            >
              Change password
            </button>
          ) : null}
          {onRecovery ? (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onRecovery();
              }}
            >
              Recovery codes
            </button>
          ) : null}
          <button
            type="button"
            role="menuitem"
            className="out"
            onClick={() => {
              setOpen(false);
              onSignOut();
            }}
          >
            Sign out
          </button>
        </div>
      ) : null}
    </div>
  );
}
