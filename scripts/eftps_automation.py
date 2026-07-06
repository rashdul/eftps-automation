#!/usr/bin/env -S /home/claude/projects/eftps-automation/.venv/bin/python3
"""
EFTPS Batch Provider — automation CLI.

EFTPS must already be open and logged in before running any command.

Commands:
  add                  Click Add, accept the Privacy Act dialog, leave wizard open
  screenshot [label]   Capture the current screen
  click <button>       Click any button by template name (see: list)
  list                 Show available button templates
"""

import sys, os, time, subprocess, argparse, logging
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

# ── Config ───────────────────────────────────────────────────────────────────
DISPLAY         = ":99"
VNC_HOST        = "localhost"
VNC_PORT        = 5900
TEMPLATES       = Path(__file__).resolve().parent / "templates"
SHOT_DIR        = Path(__file__).resolve().parent.parent / "screenshots"
LOG_DIR         = Path(__file__).resolve().parent.parent / "logs"
MATCH_THRESHOLD = 0.70

# ── Logging ──────────────────────────────────────────────────────────────────
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / f"automation_{datetime.now():%Y-%m-%d}.log"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)

ENV = {**os.environ, "DISPLAY": DISPLAY}


# ── Helper layer ─────────────────────────────────────────────────────────────

def xdo(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["xdotool"] + list(args), env=ENV,
                          capture_output=True, text=True)


def vnc_connect():
    from vncdotool import api
    client = api.connect(VNC_HOST, password=None)
    time.sleep(0.3)
    return client


def find_window(title: str) -> str | None:
    """Return the X11 window ID whose title contains `title`, or None."""
    r = xdo("search", "--name", title)
    lines = r.stdout.strip().splitlines()
    return lines[-1] if lines else None


def set_focus(wid: str):
    """Give X11 keyboard focus to `wid` using both Xlib and xdotool."""
    try:
        from Xlib import display as _xdisplay, X as _X
        dx = _xdisplay.Display(DISPLAY)
        win = dx.create_resource_object("window", int(wid))
        win.raise_window()
        win.set_input_focus(_X.RevertToParent, _X.CurrentTime)
        dx.flush()
        dx.close()
    except Exception as e:
        log.debug(f"Xlib focus failed (non-fatal): {e}")
    xdo("windowactivate", "--sync", wid)
    time.sleep(0.3)


def vnc_key(vnc, key: str):
    """Send a single key via VNC. Key names: tab, space, return, esc, f4, etc."""
    vnc.keyPress(key)
    time.sleep(0.15)


def screenshot(vnc, label: str = "screen") -> Path:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SHOT_DIR / f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{label}.png"
    vnc.captureScreen(str(path))
    log.info(f"Screenshot saved → {path.name}")
    return path


def load_image(path: Path) -> np.ndarray:
    img = Image.open(path).convert("RGB")
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def find_template(screen: np.ndarray, name: str,
                  threshold: float = MATCH_THRESHOLD) -> tuple[int, int] | None:
    """
    Multi-scale template match. Returns (cx, cy) center of best match or None.
    Tries scales 0.85–1.15 to handle minor resolution differences.
    """
    tpath = TEMPLATES / f"{name}.png"
    if not tpath.exists():
        log.error(f"Template not found: {tpath}")
        return None

    tmpl = load_image(tpath)
    th, tw = tmpl.shape[:2]
    sh, sw = screen.shape[:2]

    best_val, best_loc, best_scale = -1.0, None, 1.0
    for scale in np.linspace(0.85, 1.15, 7):
        rw, rh = int(tw * scale), int(th * scale)
        if rw < 5 or rh < 5 or rw > sw or rh > sh:
            continue
        resized = cv2.resize(tmpl, (rw, rh))
        result  = cv2.matchTemplate(screen, resized, cv2.TM_CCOEFF_NORMED)
        _, val, _, loc = cv2.minMaxLoc(result)
        if val > best_val:
            best_val, best_loc, best_scale = val, loc, scale

    if best_val >= threshold and best_loc is not None:
        cx = best_loc[0] + int(tw * best_scale / 2)
        cy = best_loc[1] + int(th * best_scale / 2)
        log.info(f"  '{name}' found at ({cx},{cy}) conf={best_val:.2f}")
        return cx, cy

    log.warning(f"  '{name}' not found (best conf={best_val:.2f} < {threshold})")
    return None


# ── Action layer ─────────────────────────────────────────────────────────────

def click_at(vnc, x: int, y: int):
    vnc.mouseMove(x, y)
    time.sleep(0.15)
    vnc.mousePress(1)
    time.sleep(0.4)


def click_template(vnc, wid: str, template_name: str,
                   retries: int = 2) -> bool:
    """
    Find `template_name` on screen, click it, verify the screen changed.
    Returns True on success.
    """
    for attempt in range(1, retries + 1):
        set_focus(wid)
        time.sleep(0.2)

        shot = screenshot(vnc, f"{template_name}_before_try{attempt}")
        screen_before = load_image(shot)

        loc = find_template(screen_before, template_name)
        if not loc:
            log.warning(f"'{template_name}' not visible (attempt {attempt}/{retries})")
            if attempt < retries:
                time.sleep(1)
            continue

        log.info(f"Clicking '{template_name}' at {loc}")
        click_at(vnc, *loc)
        time.sleep(0.6)

        shot_after = screenshot(vnc, f"{template_name}_after_try{attempt}")
        screen_after = load_image(shot_after)
        diff = np.mean(np.abs(screen_before.astype(float) - screen_after.astype(float)))

        if diff > 0.5:
            log.info(f"  Click confirmed (screen diff={diff:.2f})")
            return True

        log.warning(f"  No screen change (diff={diff:.2f}) — retrying…")
        time.sleep(0.5)

    log.error(f"Failed to click '{template_name}' after {retries} attempts.")
    return False


def accept_privacy_act(vnc) -> bool:
    """
    Accept the Privacy Act dialog.

    Root cause of intermittent failures: Java Swing requires a real mouse click
    on a component to establish internal focus before Tab can navigate buttons.
    Sending Tab+Space without first clicking inside the dialog does nothing.

    Strategy — move the PA dialog window to a fixed visible position, click
    its text area to establish Java focus, then Tab→Space to hit Accept.
    Moving the PA dialog (not EFTPS) leaves EFTPS in place so the wizard
    opens at the correct screen position afterward.

    PA dialog internal layout (size 450×445):
      text area center: ~(225, 182) relative to dialog top-left
    """
    pa_wid = find_window("PRIVACY ACT")
    if not pa_wid:
        log.warning("Privacy Act dialog not found.")
        return False

    log.info("Privacy Act dialog found — accepting…")

    # Move PA dialog to a fixed visible corner and raise it above EFTPS.
    # EFTPS stays in place so the Registration Wizard opens at the right position.
    DIALOG_X, DIALOG_Y = 50, 50
    xdo("windowmove", pa_wid, str(DIALOG_X), str(DIALOG_Y))
    time.sleep(0.2)
    xdo("windowraise", pa_wid)
    set_focus(pa_wid)
    time.sleep(0.3)

    # Click the text area to give Java Swing internal focus to a dialog component.
    # Without this, Tab has no component to move focus from and nothing happens.
    text_x = DIALOG_X + 225   # center of text area (relative offset: 225, 182)
    text_y = DIALOG_Y + 182
    vnc.mouseMove(text_x, text_y)
    time.sleep(0.2)
    vnc.mousePress(1)
    time.sleep(0.4)

    vnc_key(vnc, "tab")    # text area → Accept button
    vnc_key(vnc, "space")  # activate Accept
    time.sleep(1.5)

    if not find_window("PRIVACY ACT"):
        log.info("Privacy Act accepted ✓")
        return True

    log.warning("Tab+Space did not dismiss dialog — trying Return…")
    vnc_key(vnc, "return")
    time.sleep(1.0)

    if not find_window("PRIVACY ACT"):
        log.info("Privacy Act accepted via Return ✓")
        return True

    log.error("Could not accept Privacy Act dialog.")
    return False


# ── Command handlers ──────────────────────────────────────────────────────────

def cmd_add(vnc, main_wid: str):
    """Click Add, accept Privacy Act, leave the wizard open."""
    log.info("── add ──────────────────────────────────────────")
    ok = click_template(vnc, main_wid, "btn_add")
    if not ok:
        log.error("Could not click Add button.")
        return

    log.info("Waiting for Privacy Act dialog…")
    time.sleep(1.0)

    accepted = accept_privacy_act(vnc)
    if accepted:
        if find_window("Wizard") or find_window("Add Registration"):
            log.info("Registration wizard is open — ready for your input.")
        screenshot(vnc, "add_complete")
    else:
        screenshot(vnc, "add_pa_failed")


def cmd_screenshot(vnc, label: str):
    """Take a screenshot."""
    path = screenshot(vnc, label)
    print(f"Saved: {path}")


def cmd_click(vnc, main_wid: str, button: str):
    """Click an arbitrary button by template name."""
    log.info(f"── click {button} ────────────────────────────────")
    # Resolve bare names: "add" → "btn_add", "sync" → "btn_sync", etc.
    name = button.lower()
    if not (TEMPLATES / f"{name}.png").exists():
        for prefix in ("btn_", "tab_"):
            candidate = f"{prefix}{name}"
            if (TEMPLATES / f"{candidate}.png").exists():
                name = candidate
                break
    click_template(vnc, main_wid, name)


def cmd_list():
    """List available button templates."""
    templates = sorted(p.stem for p in TEMPLATES.glob("*.png"))
    if not templates:
        print("No templates found in:", TEMPLATES)
        return
    print("Available templates (use with: click <name>):")
    for t in templates:
        print(f"  {t}")


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="EFTPS Batch Provider automation — EFTPS must already be open.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.required = True

    sub.add_parser("add",        help="Click Add, accept Privacy Act, leave wizard open")
    sub.add_parser("list",       help="List available button templates")

    p_shot = sub.add_parser("screenshot", help="Capture the current screen")
    p_shot.add_argument("label", nargs="?", default="manual", help="File label")

    p_click = sub.add_parser("click", help="Click any button by template name")
    p_click.add_argument("button", help="Template name (e.g. btn_sync, tab_payments)")

    args = parser.parse_args()

    # list doesn't need VNC or EFTPS
    if args.command == "list":
        cmd_list()
        return 0

    # All other commands need EFTPS running
    main_wid = find_window("EFTPS Batch Provider")
    if not main_wid:
        log.error("EFTPS Batch Provider is not open. "
                  "Please launch it and log in, then run this script.")
        return 1

    log.info(f"EFTPS window found (wid={main_wid})")

    vnc = vnc_connect()
    try:
        if args.command == "add":
            cmd_add(vnc, main_wid)
        elif args.command == "screenshot":
            cmd_screenshot(vnc, args.label)
        elif args.command == "click":
            cmd_click(vnc, main_wid, args.button)
    finally:
        vnc.disconnect()

    return 0


if __name__ == "__main__":
    sys.exit(main())
