"""Watches Western's public timetable and sends a phone alert (through ntfy)
when one of the wanted Math 1228B tutorials changes from Full to Not Full.

    python watch.py           check once (this is what GitHub runs)
    python watch.py --test    check once and always send a status message
    python watch.py --loop    keep checking every 3 minutes on your own computer
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser

# ---- Settings ------------------------------------------------------------
COURSE = "Math 1228B"
# Class number -> tutorial section. 006 (class 11786) is left out on purpose.
WANTED = {
    "9115": "002",
    "9611": "003",
    "11784": "004",
    "11785": "005",
    "11787": "007",
}
LECTURE = "9114"  # Lecture 200. Never triggers an alert by itself.
STOP_AFTER = datetime(2027, 1, 13, 5, 0, tzinfo=timezone.utc)  # end of Jan 12, Toronto
LOOP_SECONDS = 180
FAILURES_BEFORE_WARNING = 3
# --------------------------------------------------------------------------

TIMETABLE = "https://studentservices.uwo.ca/secure/timetables/mastertt/ttindex.cfm?" + (
    urllib.parse.urlencode({
        "subject": "MATH", "Designation": "B", "catalognbr": "1228",
        "CourseTime": "All", "Component": "All", "time": "", "end_time": "",
        "day": ["m", "tu", "w", "th", "f"], "Campus": "Any", "command": "search",
    }, doseq=True)
)
TIMETABLE = os.environ.get("TIMETABLE_URL") or TIMETABLE
NTFY = os.environ.get("NTFY_URL") or "https://ntfy.sh/"
STUDENT_CENTER = "https://student.uwo.ca/"
STATE_FILE = "state.json"


class Cells(HTMLParser):
    """Collects the text of every table cell, in page order."""

    def __init__(self):
        super().__init__()
        self.cells = []
        self.open = []

    def handle_starttag(self, tag, attrs):
        if tag == "td":
            self.cells.append("")
            self.open.append(len(self.cells) - 1)

    def handle_endtag(self, tag):
        if tag == "td" and self.open:
            self.open.pop()

    def handle_data(self, data):
        if self.open:
            self.cells[self.open[-1]] += data


def read_statuses(html):
    """Returns {class number: True if open, False if full}."""
    parser = Cells()
    parser.feed(html)
    cells = [" ".join(c.split()) for c in parser.cells]
    found = {}
    for number in [*WANTED, LECTURE]:
        kind = "LEC" if number == LECTURE else "TUT"
        for i, cell in enumerate(cells):
            if cell != number or i == 0 or cells[i - 1] != kind:
                continue
            for later in cells[i + 1:]:
                if later in ("LEC", "TUT", "LAB"):
                    break  # reached the next section without seeing a status
                if later.lower() in ("full", "not full"):
                    found[number] = later.lower() == "not full"
                    break
    missing = [WANTED[n] for n in WANTED if n not in found]
    if missing:
        raise RuntimeError("couldn't find tutorial " + ", ".join(missing) + " on the page")
    return found


def fetch():
    request = urllib.request.Request(TIMETABLE, headers={"User-Agent": "Mozilla/5.0 (course seat checker)"})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return reply.read().decode("utf-8", "replace")


def send(topic, title, message, priority=3):
    body = json.dumps({
        "topic": topic, "title": title, "message": message,
        "priority": priority, "click": STUDENT_CENTER,
    }).encode()
    request = urllib.request.Request(NTFY, data=body, headers={"Content-Type": "application/json"})
    urllib.request.urlopen(request, timeout=30).close()


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"alerted": [], "failures": 0}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def check(topic, test=False):
    """One check. Returns True if the timetable could be read."""
    state = load_state()
    try:
        statuses = read_statuses(fetch())
    except Exception as error:
        state["failures"] += 1
        print(f"Check failed ({state['failures']} in a row): {error}")
        if test or state["failures"] == FAILURES_BEFORE_WARNING:
            send(topic, f"{COURSE} watcher has a problem",
                 f"It can't read the timetable: {error}. Check it by hand for now.", 4)
        save_state(state)
        return False

    state["failures"] = 0
    open_now = [n for n in WANTED if statuses[n]]
    summary = ", ".join(f"{WANTED[n]} {'OPEN' if statuses[n] else 'full'}" for n in WANTED)
    print(datetime.now().strftime("%b %d %H:%M"), summary)

    if test:
        send(topic, f"{COURSE} watcher is working", f"Tutorials right now: {summary}")

    # Alert once per opening. A tutorial that fills up and reopens alerts again.
    new = [n for n in open_now if n not in state["alerted"]]
    if new:
        lines = [f"Tutorial {WANTED[n]} (class number {n})" for n in new]
        if statuses.get(LECTURE) is False:
            lines.append("Heads up: lecture 200 shows full right now.")
        lines.append("Tap to open Student Center.")
        send(topic, f"{COURSE}: spot open!", "\n".join(lines), 5)
    # Say so when a tutorial you were alerted about fills up again.
    closed = [n for n in state["alerted"] if n in WANTED and n not in open_now]
    if closed:
        send(topic, f"{COURSE}: spot closed",
             "\n".join(f"Tutorial {WANTED[n]} is full again." for n in closed))
    state["alerted"] = open_now
    save_state(state)
    return True


def main():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic and "--loop" in sys.argv:
        topic = input("Your ntfy topic name: ").strip()
    if not topic:
        sys.exit("No ntfy topic set. Add a repository secret named NTFY_TOPIC.")

    if "--loop" in sys.argv:
        check(topic, test=True)
        while datetime.now(timezone.utc) < STOP_AFTER:
            time.sleep(LOOP_SECONDS)
            try:
                check(topic)
            except OSError as error:
                print("Couldn't send the alert, will retry:", error)
        return

    if datetime.now(timezone.utc) >= STOP_AFTER:
        print("The add deadline has passed, so there's nothing to check.")
        return
    test = "--test" in sys.argv
    if not check(topic, test) and test:
        sys.exit(1)


if __name__ == "__main__":
    main()
