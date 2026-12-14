#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Social Architecture
===================
A small, fully local command-line tool to organise and reflect on your social
relationships. Data lives in a JSON file (social_database.json) and a Markdown
dashboard for Obsidian is regenerated every time the data changes.

Only the Python standard library is used. Nothing ever leaves your computer.
The levels and scores are personal organisational indicators, not objective
measures of human worth.
"""

import copy
import json
import os
import shutil
import sys
import tempfile
import uuid
from collections import Counter
from datetime import date, datetime
from pathlib import Path

# --------------------------------------------------------------------------
# Paths and constants
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "social_database.json"
BACKUP_DIR = BASE_DIR / "backups"
OBSIDIAN_DIR = BASE_DIR / "Obsidian"
DASHBOARD_PATH = OBSIDIAN_DIR / "Social Architecture.md"

MAX_BACKUPS = 100          # oldest backups beyond this number are pruned
LIST_LIMIT = 30            # above this, person pickers do not print a numbered list
TREND_THRESHOLD = 2.0      # score change (points) needed to call a trend
DATE_FORMAT = "%Y-%m-%d"
CANCEL_WORD = ":q"         # typed at any prompt to cancel the operation

# (key, label, weight in %, guiding question). Weights add up to 100.
CRITERIA = [
    ("positivity", "Positivity", 15,
     "Does this person generally contribute positively to interactions?"),
    ("ambition", "Ambition", 15,
     "Does this person encourage learning, curiosity and personal development?"),
    ("reciprocity", "Reciprocity", 25,
     "Is the relationship mutually supportive?"),
    ("loyalty", "Loyalty", 20,
     "Is there consistency, honesty and reliability in the relationship?"),
    ("respect", "Respect", 15,
     "Does this person respect boundaries, opinions and personal goals?"),
    ("mutual_growth", "Mutual Growth", 10,
     "Do both individuals contribute positively to each other's development?"),
]

LEVELS = {
    0: "Acquaintance",
    1: "Contact",
    2: "Companion",
    3: "Friend",
    4: "Close Friend",
    5: "Inner Circle",
}
# (minimum score, level), checked from the top.
LEVEL_THRESHOLDS = [(90, 5), (75, 4), (60, 3), (40, 2), (20, 1), (0, 0)]

TREND_SYMBOLS = {"Improving": "▲", "Stable": "►", "Declining": "▼"}

# Editable personal fields: (key, label, kind)
PERSONAL_FIELDS = [
    ("name", "Name / identifier", "name"),
    ("registration_date", "Date of registration", "date_required"),
    ("meeting_place", "Place of first meeting", "text"),
    ("meeting_context", "Meeting context", "text"),
    ("first_meeting_date", "Date of first meeting", "date"),
    ("relationship_description", "Current relationship description", "text"),
    ("shared_interests", "Shared interests", "list"),
    ("additional_information", "Additional observations", "text"),
    ("notes", "Free-form notes", "text"),
]
TOP_LEVEL_FIELDS = ("name", "registration_date")


class Cancelled(Exception):
    """Raised when the user cancels the current operation."""


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def today_str():
    return date.today().strftime(DATE_FORMAT)


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def parse_date(text):
    """Parse YYYY-MM-DD. Raises ValueError if invalid."""
    return datetime.strptime(text.strip(), DATE_FORMAT).date()


def normalize_name(name):
    """Case-insensitive, whitespace-insensitive form used for duplicate checks."""
    return " ".join(name.split()).casefold()


def one_line(text):
    return " ".join(str(text).split())


def truncate(text, width):
    text = one_line(text)
    return text if len(text) <= width else text[: width - 3] + "..."


def format_score(score):
    return f"{score:g}"


def format_delta(delta):
    return "0" if delta == 0 else f"{delta:+g}"


def level_label(level):
    return f"Level {level} — {LEVELS[level]}"


def bar(score):
    return "█" * score + "░" * (5 - score)


# --------------------------------------------------------------------------
# Scoring, levels and history logic (no input/output here)
# --------------------------------------------------------------------------
def validate_scores(scores):
    """Every criterion must be a whole number from 0 to 5."""
    if not isinstance(scores, dict):
        raise ValueError("Scores must be an object.")
    for key, _label, _weight, _question in CRITERIA:
        value = scores.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 5:
            raise ValueError(f"Score '{key}' must be a whole number from 0 to 5.")


def compute_weighted_score(scores):
    """Score = (sum of criterion_score x criterion_weight) / 5, from 0 to 100."""
    total = sum(scores[key] * weight for key, _l, weight, _q in CRITERIA) / 5
    total = round(total, 1)
    return int(total) if total == int(total) else total


def level_for_score(score):
    for minimum, level in LEVEL_THRESHOLDS:
        if score >= minimum:
            return level
    return 0


def build_evaluation(scores, comments="", eval_date=None):
    """Create one history entry. Scores are validated first."""
    validate_scores(scores)
    weighted = compute_weighted_score(scores)
    return {
        "date": eval_date or today_str(),
        "scores": {key: scores[key] for key, _l, _w, _q in CRITERIA},
        "weighted_score": weighted,
        "level": level_for_score(weighted),
        "comments": comments,
    }


def sorted_history(person):
    """History ordered by date (stable: same-day entries keep insertion order)."""
    return sorted(person["evaluation_history"], key=lambda entry: entry["date"])


def latest_evaluation(person):
    history = sorted_history(person)
    return history[-1] if history else None


def trend_label(delta):
    if delta >= TREND_THRESHOLD:
        return "Improving"
    if delta <= -TREND_THRESHOLD:
        return "Declining"
    return "Stable"


def trend_info(person):
    """Compare the latest evaluation with the previous and the first one."""
    history = sorted_history(person)
    if len(history) < 2:
        return None
    first, previous, latest = history[0], history[-2], history[-1]
    step = latest["weighted_score"] - previous["weighted_score"]
    overall = latest["weighted_score"] - first["weighted_score"]
    return {
        "first": first,
        "previous": previous,
        "latest": latest,
        "step": step,
        "overall": overall,
        "label": trend_label(step),
        "overall_label": trend_label(overall),
        "criteria_changes": {
            key: latest["scores"][key] - previous["scores"][key]
            for key, _l, _w, _q in CRITERIA
        },
    }


def trend_text(person):
    trend = trend_info(person)
    if trend is None:
        return "-"
    return f"{TREND_SYMBOLS[trend['label']]} {format_delta(trend['step'])}"


# --------------------------------------------------------------------------
# People helpers
# --------------------------------------------------------------------------
def blank_info():
    return {
        "meeting_place": "",
        "meeting_context": "",
        "first_meeting_date": "",
        "shared_interests": [],
        "relationship_description": "",
        "additional_information": "",
        "notes": "",
    }


def generate_id(db):
    """Short unique identifier, checked against existing ones."""
    existing = {person["id"] for person in db["people"]}
    while True:
        new_id = "p_" + uuid.uuid4().hex[:8]
        if new_id not in existing:
            return new_id


def new_person_record(db, name, registration_date, info):
    return {
        "id": generate_id(db),
        "name": name,
        "registration_date": registration_date,
        "personal_information": info,
        "evaluation_history": [],
    }


def find_duplicates(db, name, ignore_id=None):
    key = normalize_name(name)
    return [
        person for person in db["people"]
        if person["id"] != ignore_id and normalize_name(person["name"]) == key
    ]


def person_sort_key(person):
    return (person["name"].casefold(), person["id"])


def ordered_people(db):
    return sorted(db["people"], key=person_sort_key)


def get_field(person, key):
    if key in TOP_LEVEL_FIELDS:
        return person[key]
    return person["personal_information"][key]


def set_field(person, key, value):
    if key in TOP_LEVEL_FIELDS:
        person[key] = value
    else:
        person["personal_information"][key] = value


# --------------------------------------------------------------------------
# Safe file writing, backups, loading and validation
# --------------------------------------------------------------------------
def atomic_write_text(path, text):
    """Write to a temporary file in the same folder, then atomically replace.

    If anything fails, the original file is untouched.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def list_backups():
    """Backups, newest first (file names contain a sortable timestamp)."""
    if not BACKUP_DIR.exists():
        return []
    return sorted(BACKUP_DIR.glob("social_database_*.json"), reverse=True)


def create_backup():
    """Copy the current database into backups/ before it gets modified."""
    if not DB_PATH.exists():
        return None
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    target = BACKUP_DIR / f"social_database_{stamp}.json"
    shutil.copy2(DB_PATH, target)
    for old in list_backups()[MAX_BACKUPS:]:
        try:
            old.unlink()
        except OSError:
            pass
    return target


def empty_db():
    return {"last_update": "", "people": []}


def check_date(value, label):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a date written YYYY-MM-DD.")
    try:
        parse_date(value)
    except ValueError:
        raise ValueError(f"{label} is not a valid YYYY-MM-DD date: {value!r}.")


def validate_database(data):
    """Check the structure of loaded data and fill harmless missing fields.

    Raises ValueError describing the first problem found.
    """
    if not isinstance(data, dict) or not isinstance(data.get("people"), list):
        raise ValueError("The file must contain a JSON object with a 'people' list.")
    seen_ids = set()
    for index, person in enumerate(data["people"], start=1):
        where = f"Person #{index}"
        if not isinstance(person, dict):
            raise ValueError(f"{where} is not an object.")
        person_id = person.get("id")
        if not isinstance(person_id, str) or not person_id.strip():
            raise ValueError(f"{where} has no valid 'id'.")
        if person_id in seen_ids:
            raise ValueError(f"The id '{person_id}' appears more than once.")
        seen_ids.add(person_id)
        if not isinstance(person.get("name"), str) or not person["name"].strip():
            raise ValueError(f"{where} has no valid 'name'.")
        check_date(person.get("registration_date"), f"{where}: registration_date")

        info = person.setdefault("personal_information", {})
        if not isinstance(info, dict):
            raise ValueError(f"{where}: 'personal_information' must be an object.")
        for key, default in blank_info().items():
            value = info.get(key, default)
            if value is None:
                value = default
            if key == "shared_interests":
                if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                    raise ValueError(f"{where}: 'shared_interests' must be a list of text.")
            elif not isinstance(value, str):
                raise ValueError(f"{where}: '{key}' must be text.")
            info[key] = value
        if info["first_meeting_date"]:
            check_date(info["first_meeting_date"], f"{where}: first_meeting_date")

        history = person.setdefault("evaluation_history", [])
        if not isinstance(history, list):
            raise ValueError(f"{where}: 'evaluation_history' must be a list.")
        for number, entry in enumerate(history, start=1):
            label = f"{where}, evaluation #{number}"
            if not isinstance(entry, dict):
                raise ValueError(f"{label} is not an object.")
            check_date(entry.get("date"), f"{label}: date")
            validate_scores(entry.get("scores"))
            score = entry.get("weighted_score")
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                entry["weighted_score"] = compute_weighted_score(entry["scores"])
            level = entry.get("level")
            if isinstance(level, bool) or level not in LEVELS:
                entry["level"] = level_for_score(entry["weighted_score"])
            comments = entry.get("comments", "")
            entry["comments"] = comments if isinstance(comments, str) else ""
    data.setdefault("last_update", "")
    return data


def read_database_file(path):
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    try:
        return validate_database(data)
    except (TypeError, KeyError, AttributeError) as error:
        raise ValueError(f"Unexpected structure in the file: {error}")


def save_database(db):
    """Back up the current file, write the new one atomically, refresh Obsidian.

    Returns the path of the backup that was created (or None).
    """
    db["last_update"] = now_str()
    backup = create_backup()
    atomic_write_text(DB_PATH, json.dumps(db, indent=2, ensure_ascii=False) + "\n")
    refresh_dashboard(db)
    return backup


def find_latest_valid_backup():
    for path in list_backups():
        try:
            return path, read_database_file(path)
        except (OSError, ValueError):
            continue
    return None, None


def recover_database(reason):
    """The database is missing or damaged: let the user choose what happens."""
    print("\n" + "!" * 60)
    print(" Problem with the database: " + str(reason))
    print("!" * 60)
    backup_path, backup_data = find_latest_valid_backup()
    print("\nWhat would you like to do?")
    if backup_path:
        print(f"  1. Restore the most recent valid backup ({backup_path.name})")
    suffix = " (the damaged file is kept aside, never deleted)" if DB_PATH.exists() else ""
    print("  2. Start with a new empty database" + suffix)
    print("  3. Quit without changing anything")
    while True:
        try:
            choice = input("Your choice: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            sys.exit(1)
        if choice == "3":
            sys.exit(0)
        if choice == "1" and backup_path:
            data = backup_data
            break
        if choice == "2":
            data = empty_db()
            break
        print("Please enter a valid choice.")
    if DB_PATH.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        kept = DB_PATH.parent / f"social_database.corrupted_{stamp}.json"
        os.replace(DB_PATH, kept)
        print(f"The damaged file was kept as: {kept.name}")
    save_database(data)
    print("Database ready.")
    return data


def load_database():
    if not DB_PATH.exists():
        if list_backups():
            return recover_database("the database file is missing, but backups exist")
        print("No database found. Creating a new empty database.")
        db = empty_db()
        save_database(db)
        return db
    try:
        return read_database_file(DB_PATH)
    except (OSError, ValueError) as error:  # includes JSON and encoding errors
        return recover_database(error)


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------
def compute_statistics(db):
    people = db["people"]
    evaluated = [(p, latest_evaluation(p)) for p in people if p["evaluation_history"]]
    level_counts = {level: 0 for level in LEVELS}
    for _person, entry in evaluated:
        level_counts[entry["level"]] += 1

    scores = [entry["weighted_score"] for _p, entry in evaluated]
    best = max(evaluated, key=lambda pe: pe[1]["weighted_score"]) if evaluated else None
    worst = min(evaluated, key=lambda pe: pe[1]["weighted_score"]) if evaluated else None
    criteria_average = {}
    if evaluated:
        for key, _l, _w, _q in CRITERIA:
            criteria_average[key] = round(
                sum(entry["scores"][key] for _p, entry in evaluated) / len(evaluated), 2)

    trends = {"Improving": 0, "Stable": 0, "Declining": 0}
    for person, _entry in evaluated:
        trend = trend_info(person)
        if trend:
            trends[trend["label"]] += 1

    contexts = {}
    for person in people:
        raw = person["personal_information"]["meeting_context"].strip()
        if raw:
            contexts.setdefault(raw.casefold(), [raw, 0])[1] += 1
    top_contexts = sorted(contexts.values(), key=lambda c: (-c[1], c[0].casefold()))[:5]

    return {
        "total": len(people),
        "evaluated": len(evaluated),
        "not_evaluated": len(people) - len(evaluated),
        "total_evaluations": sum(len(p["evaluation_history"]) for p in people),
        "level_counts": level_counts,
        "average": round(sum(scores) / len(scores), 1) if scores else None,
        "best": (best[0]["name"], best[1]["weighted_score"]) if best else None,
        "worst": (worst[0]["name"], worst[1]["weighted_score"]) if worst else None,
        "criteria_average": criteria_average,
        "trends": trends,
        "top_contexts": top_contexts,
    }


# --------------------------------------------------------------------------
# Markdown (Obsidian) dashboard
# --------------------------------------------------------------------------
def md_cell(text):
    """Make text safe inside a Markdown table cell."""
    return one_line(text).replace("|", "\\|")


def clean_heading(name):
    """Remove characters that break Obsidian heading links."""
    bad = set('#^[]|:*`\\')
    cleaned = "".join(" " if (ch in bad or ch in "\r\n\t") else ch for ch in name)
    return " ".join(cleaned.split())


def build_headings(people):
    """One unique heading per person (id appended only when names collide)."""
    counts = Counter(clean_heading(p["name"]).casefold() for p in people)
    headings = {}
    for person in people:
        base = clean_heading(person["name"])
        if not base:
            headings[person["id"]] = person["id"]
        elif counts[base.casefold()] > 1:
            headings[person["id"]] = f"{base} ({person['id']})"
        else:
            headings[person["id"]] = base
    return headings


def quote_block(label, text):
    lines = ["", f"**{label}**", ""]
    if text.strip():
        for part in text.strip().splitlines():
            lines.append("> " + part if part.strip() else ">")
    else:
        lines.append("_—_")
    return lines


def mermaid_evolution(person):
    history = sorted_history(person)
    title = one_line(person["name"]).replace('"', "'").replace("\\", "")
    dates = ", ".join(f'"{entry["date"]}"' for entry in history)
    values = ", ".join(format_score(entry["weighted_score"]) for entry in history)
    return [
        "```mermaid",
        "xychart-beta",
        f'    title "{title} - score evolution"',
        f"    x-axis [{dates}]",
        '    y-axis "Score" 0 --> 100',
        f"    line [{values}]",
        "```",
    ]


def person_markdown(person, heading):
    info = person["personal_information"]
    latest = latest_evaluation(person)
    lines = [f"### {heading}", ""]
    if latest:
        lines.append(f"- **Relationship level:** {level_label(latest['level'])}")
        lines.append(f"- **Current weighted score:** {format_score(latest['weighted_score'])} / 100 "
                     f"(evaluated on {latest['date']})")
    else:
        lines.append("- **Relationship level:** not evaluated yet")
        lines.append("- **Current weighted score:** —")
    lines.append(f"- **ID:** `{person['id']}`")
    lines.append(f"- **Registered on:** {person['registration_date']}")
    lines.append(f"- **Place of first meeting:** {one_line(info['meeting_place']) or '—'}")
    lines.append(f"- **Meeting context:** {one_line(info['meeting_context']) or '—'}")
    lines.append(f"- **First meeting date:** {info['first_meeting_date'] or '—'}")
    lines.append(f"- **Shared interests:** {', '.join(info['shared_interests']) or '—'}")
    lines.append(f"- **Relationship description:** {one_line(info['relationship_description']) or '—'}")
    lines += quote_block("Additional information", info["additional_information"])
    lines += quote_block("Personal notes", info["notes"])

    if latest:
        lines += ["", "**Evaluation criteria breakdown (latest evaluation)**", "",
                  "| Criterion | Weight | Score |", "|---|---:|---|"]
        for key, label, weight, _q in CRITERIA:
            score = latest["scores"][key]
            lines.append(f"| {label} | {weight}% | {bar(score)} {score}/5 |")

        lines += ["", "**Historical evolution**", "",
                  "| Date | Score | Level | Change | Comments |", "|---|---:|---|---:|---|"]
        previous_score = None
        for entry in sorted_history(person):
            change = "—" if previous_score is None else format_delta(entry["weighted_score"] - previous_score)
            lines.append(f"| {entry['date']} | {format_score(entry['weighted_score'])} | "
                         f"{level_label(entry['level'])} | {change} | {md_cell(entry['comments'])} |")
            previous_score = entry["weighted_score"]

        trend = trend_info(person)
        if trend:
            lines += ["", f"Trend: {TREND_SYMBOLS[trend['label']]} **{trend['label']}** "
                          f"({format_delta(trend['step'])} since the previous evaluation, "
                          f"{format_delta(trend['overall'])} since the first one)", ""]
            lines += mermaid_evolution(person)
    lines += ["", "---", ""]
    return lines


def build_dashboard(db):
    """Return the whole Obsidian dashboard as Markdown text."""
    stats = compute_statistics(db)
    people = ordered_people(db)
    headings = build_headings(people)
    updated = db.get("last_update") or now_str()

    out = ["---", "tags: [social-architecture]", f'updated: "{updated}"', "---", "",
           "# Social Architecture", "",
           "> [!info] About this note",
           "> Generated automatically by Social Architecture (`main.py`). Changes made here are "
           "overwritten: edit your data through the application.",
           "> Levels and scores are personal organisational indicators, not objective measures of human worth.",
           "", "## Global Dashboard", "",
           "| Metric | Value |", "|---|---|",
           f"| Total registered people | {stats['total']} |",
           f"| Evaluated people | {stats['evaluated']} |",
           f"| Not yet evaluated | {stats['not_evaluated']} |",
           f"| Total evaluations recorded | {stats['total_evaluations']} |"]
    if stats["average"] is not None:
        out.append(f"| Average current score | {format_score(stats['average'])} / 100 |")
        out.append(f"| Highest current score | {md_cell(stats['best'][0])} ({format_score(stats['best'][1])}) |")
        out.append(f"| Lowest current score | {md_cell(stats['worst'][0])} ({format_score(stats['worst'][1])}) |")
    trends = stats["trends"]
    out.append(f"| Trends (people with 2+ evaluations) | ▲ {trends['Improving']} improving · "
               f"► {trends['Stable']} stable · ▼ {trends['Declining']} declining |")
    out.append(f"| Latest database update | {updated} |")

    out += ["", "### People per level", "", "| Level | People | Share |", "|---|---:|---:|"]
    for level in sorted(LEVELS, reverse=True):
        count = stats["level_counts"][level]
        share = (count * 100 / stats["evaluated"]) if stats["evaluated"] else 0
        out.append(f"| {level_label(level)} | {count} | {share:.0f}% |")
    if stats["evaluated"]:
        out += ["", "```mermaid", "pie showData title People per level"]
        for level in sorted(LEVELS, reverse=True):
            if stats["level_counts"][level]:
                out.append(f'    "Level {level} - {LEVELS[level]}" : {stats["level_counts"][level]}')
        out.append("```")
        out += ["", "### Average score per criterion", "",
                "| Criterion | Weight | Average (0-5) |", "|---|---:|---:|"]
        for key, label, weight, _q in CRITERIA:
            out.append(f"| {label} | {weight}% | {stats['criteria_average'][key]:g} |")
    if stats["top_contexts"]:
        out += ["", "### Most common meeting contexts", "", "| Context | People |", "|---|---:|"]
        for label, count in stats["top_contexts"]:
            out.append(f"| {md_cell(label)} | {count} |")

    # Global overview: people grouped by level, best score first.
    out += ["", "## Global Overview", ""]
    groups = {level: [] for level in LEVELS}
    not_evaluated = []
    for person in people:
        latest = latest_evaluation(person)
        if latest:
            groups[latest["level"]].append((person, latest))
        else:
            not_evaluated.append(person)
    for level in sorted(LEVELS, reverse=True):
        members = sorted(groups[level], key=lambda pe: (-pe[1]["weighted_score"], person_sort_key(pe[0])))
        out += [f"### {level_label(level)} ({len(members)})", ""]
        if not members:
            out += ["_No one yet._", ""]
            continue
        out += ["| Person | Score | Trend | Last evaluation |", "|---|---:|---|---|"]
        for person, latest in members:
            link = f"[[#{headings[person['id']]}\\|{md_cell(clean_heading(person['name']) or person['id'])}]]"
            out.append(f"| {link} | {format_score(latest['weighted_score'])} | "
                       f"{trend_text(person)} | {latest['date']} |")
        out.append("")
    out += [f"### Not yet evaluated ({len(not_evaluated)})", ""]
    if not_evaluated:
        out += ["| Person | Registered on |", "|---|---|"]
        for person in not_evaluated:
            link = f"[[#{headings[person['id']]}\\|{md_cell(clean_heading(person['name']) or person['id'])}]]"
            out.append(f"| {link} | {person['registration_date']} |")
    else:
        out.append("_Everyone has been evaluated._")
    out.append("")

    out += ["## Individual Profiles", ""]
    if not people:
        out.append("_No one registered yet._")
    for person in people:
        out += person_markdown(person, headings[person["id"]])
    return "\n".join(out).rstrip() + "\n"


def write_dashboard(db):
    atomic_write_text(DASHBOARD_PATH, build_dashboard(db))
    return DASHBOARD_PATH


def refresh_dashboard(db):
    """Called after every save. A failure here never endangers the JSON data."""
    try:
        write_dashboard(db)
        return True
    except OSError as error:
        print(f"Warning: the Obsidian dashboard could not be updated ({error}). "
              "Your data is safe in the JSON file; use option 9 to retry.")
        return False


# --------------------------------------------------------------------------
# Terminal input helpers (every prompt can be cancelled with ":q")
# --------------------------------------------------------------------------
def ask(prompt):
    try:
        raw = input(prompt + ": ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise Cancelled()
    if raw.lower() == CANCEL_WORD:
        raise Cancelled()
    return raw


def ask_text(label, required=False, current=None):
    """Free text. With `current`, Enter keeps it and '-' clears it (if optional)."""
    while True:
        if current is None:
            hint = "" if required else " (optional, Enter to skip)"
        else:
            hint = " (Enter = keep" + ("" if required else ", '-' = clear") + ")"
        raw = ask(label + hint)
        if current is not None:
            if raw == "":
                return current
            if raw == "-" and not required:
                return ""
        if raw == "":
            if required:
                print("  This field is required.")
                continue
            return ""
        return raw


def ask_date(label, required=False, current=None, default=None):
    """Date written YYYY-MM-DD, never in the future."""
    while True:
        if current is not None:
            hint = " (YYYY-MM-DD, Enter = keep" + ("" if required else ", '-' = clear") + ")"
        elif default:
            hint = f" (YYYY-MM-DD, Enter = {default})"
        else:
            hint = " (YYYY-MM-DD" + ("" if required else ", optional") + ")"
        raw = ask(label + hint)
        if raw == "":
            if current is not None:
                return current
            if default:
                return default
            if required:
                print("  This field is required.")
                continue
            return ""
        if raw == "-" and current is not None and not required:
            return ""
        try:
            parsed = parse_date(raw)
        except ValueError:
            print("  Invalid date. Use the format YYYY-MM-DD, for example 2026-12-13.")
            continue
        if parsed > date.today():
            print("  The date cannot be in the future.")
            continue
        return parsed.strftime(DATE_FORMAT)


def ask_list(label, current=None):
    """Comma-separated list. With `current`, Enter keeps it and '-' clears it."""
    if current is None:
        raw = ask(label + " (comma-separated, optional)")
    else:
        raw = ask(label + " (Enter = keep, '-' = clear)")
        if raw == "":
            return list(current)
        if raw == "-":
            return []
    items, seen = [], set()
    for part in raw.split(","):
        part = part.strip()
        if part and part.casefold() not in seen:
            seen.add(part.casefold())
            items.append(part)
    return items


def ask_int(label, minimum, maximum, default=None):
    while True:
        hint = f" [{minimum}-{maximum}" + (f", Enter = {default}" if default is not None else "") + "]"
        raw = ask(label + hint)
        if raw == "" and default is not None:
            return default
        try:
            value = int(raw)
        except ValueError:
            print("  Please enter a whole number.")
            continue
        if not minimum <= value <= maximum:
            print(f"  The number must be between {minimum} and {maximum}.")
            continue
        return value


def ask_yes_no(label, default=False):
    hint = " [Y/n]" if default else " [y/N]"
    while True:
        raw = ask(label + hint).lower()
        if raw == "":
            return default
        if raw in ("y", "yes", "o", "oui"):
            return True
        if raw in ("n", "no", "non"):
            return False
        print("  Please answer y or n.")


# --------------------------------------------------------------------------
# Terminal display helpers
# --------------------------------------------------------------------------
LINE = "=" * 64


def header(title):
    print("\n" + LINE)
    print(f"  {title}")
    print(LINE)
    print(f"  (type {CANCEL_WORD} at any prompt to cancel without changing anything)")


def pause():
    try:
        input("\nPress Enter to return to the menu...")
    except (EOFError, KeyboardInterrupt):
        print()


def print_people_table(people, numbered=True):
    print(f"\n  {'No.':>4}  {'ID':<10}  {'Name':<26}  {'Level':<24}  {'Score':>6}  {'Evals':>5}  Trend")
    print("  " + "-" * 92)
    for index, person in enumerate(people, start=1):
        latest = latest_evaluation(person)
        level = level_label(latest["level"]) if latest else "not evaluated"
        score = format_score(latest["weighted_score"]) if latest else "-"
        number = str(index) if numbered else ""
        print(f"  {number:>4}  {person['id']:<10}  {truncate(person['name'], 26):<26}  "
              f"{level:<24}  {score:>6}  {len(person['evaluation_history']):>5}  {trend_text(person)}")


def select_person(db, action, people=None):
    """Let the user pick a person by number, ID or part of the name."""
    pool = ordered_people(db) if people is None else sorted(people, key=person_sort_key)
    if not pool:
        print("\nNo one is registered yet. Use option 1 to add a person.")
        return None
    show_numbers = len(pool) <= LIST_LIMIT
    if show_numbers:
        print_people_table(pool)
        prompt = f"\nPerson to {action} (number, ID or part of the name)"
    else:
        print(f"\n{len(pool)} people available.")
        prompt = f"Person to {action} (ID or part of the name)"
    while True:
        raw = ask(prompt)
        if not raw:
            continue
        if show_numbers and raw.isdigit():
            number = int(raw)
            if 1 <= number <= len(pool):
                return pool[number - 1]
            print("  There is no such number in the list.")
            continue
        matches = [p for p in pool if p["id"].lower() == raw.lower()]
        if not matches:
            matches = [p for p in pool if normalize_name(p["name"]) == normalize_name(raw)]
        if not matches:
            matches = [p for p in pool if normalize_name(raw) in normalize_name(p["name"])]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            print("  No match. Try again, or type :q to cancel.")
            continue
        print(f"  {len(matches)} people match. Please be more specific (use the ID if needed):")
        print_people_table(matches, numbered=False)


def display_value(value):
    if isinstance(value, list):
        value = ", ".join(value)
    return truncate(value, 40) if value else "-"


def print_history_table(person):
    print(f"    {'Date':<12} {'Score':>6}  {'Level':<24} {'Change':>7}  Comments")
    previous = None
    for entry in sorted_history(person):
        change = "-" if previous is None else format_delta(entry["weighted_score"] - previous)
        print(f"    {entry['date']:<12} {format_score(entry['weighted_score']):>6}  "
              f"{level_label(entry['level']):<24} {change:>7}  {truncate(entry['comments'], 30)}")
        previous = entry["weighted_score"]


def print_comparison(person):
    """Compare the latest evaluation with the previous one and show trends."""
    trend = trend_info(person)
    if trend is None:
        print("\n  Comparison: at least two evaluations are needed.")
        return
    prev, last = trend["previous"], trend["latest"]
    print(f"\n  Comparison: previous ({prev['date']}) vs current ({last['date']})")
    print(f"    {'Criterion':<16}{'Previous':>9}{'Current':>9}{'Change':>8}")
    for key, label, _w, _q in CRITERIA:
        print(f"    {label:<16}{prev['scores'][key]:>9}{last['scores'][key]:>9}"
              f"{format_delta(trend['criteria_changes'][key]):>8}")
    print(f"    {'Weighted score':<16}{format_score(prev['weighted_score']):>9}"
          f"{format_score(last['weighted_score']):>9}{format_delta(trend['step']):>8}")
    print(f"    Level: {level_label(prev['level'])}  ->  {level_label(last['level'])}")
    print(f"    Trend: {TREND_SYMBOLS[trend['label']]} {trend['label']} "
          f"({format_delta(trend['step'])} since the previous evaluation, "
          f"{format_delta(trend['overall'])} since the first one on {trend['first']['date']})")
    improved = [label for key, label, _w, _q in CRITERIA if trend["criteria_changes"][key] > 0]
    declined = [label for key, label, _w, _q in CRITERIA if trend["criteria_changes"][key] < 0]
    if improved:
        print("    Positive changes: " + ", ".join(improved))
    if declined:
        print("    Negative changes: " + ", ".join(declined))


def print_profile(person):
    info = person["personal_information"]
    header(f"Profile: {person['name']}")

    def show(label, value):
        print(f"  {label:<28}{display_value(value) if not isinstance(value, str) else (value or '-')}")

    show("ID", person["id"])
    show("Registered on", person["registration_date"])
    show("Place of first meeting", info["meeting_place"])
    show("Meeting context", info["meeting_context"])
    show("First meeting date", info["first_meeting_date"])
    show("Relationship description", info["relationship_description"])
    show("Shared interests", info["shared_interests"])
    show("Additional observations", info["additional_information"])
    show("Notes", info["notes"])

    latest = latest_evaluation(person)
    if not latest:
        print("\n  Not evaluated yet. Use option 2 to add a first evaluation.")
        return
    print(f"\n  Current level: {level_label(latest['level'])}")
    print(f"  Current score: {format_score(latest['weighted_score'])} / 100 (evaluated on {latest['date']})")
    print("\n  Criteria (latest evaluation):")
    for key, label, weight, _q in CRITERIA:
        score = latest["scores"][key]
        print(f"    {label:<16}{weight:>3}%   {bar(score)} {score}/5")
    print(f"\n  Evaluation history ({len(person['evaluation_history'])} entries):")
    print_history_table(person)
    print_comparison(person)


# --------------------------------------------------------------------------
# Menu actions
# --------------------------------------------------------------------------
def run_evaluation(db, person):
    """Ask for six scores, then APPEND a new entry. Old entries are never touched."""
    header(f"Evaluation: {person['name']}")
    print("  Base your scores on behavior you have actually observed,")
    print("  not on assumptions about this person's personality. Scores go from 0 to 5.")
    previous = latest_evaluation(person)
    if previous:
        print(f"\n  Last evaluation: {previous['date']} - {format_score(previous['weighted_score'])} / 100, "
              f"{level_label(previous['level'])}")
        print("  Press Enter on a criterion to reuse its previous score.")
    scores = {}
    for key, label, weight, question in CRITERIA:
        print(f"\n  {label} ({weight}%): {question}")
        default = previous["scores"][key] if previous else None
        scores[key] = ask_int("  Score", 0, 5, default)
    comments = ask_text("\nComments")
    eval_date = ask_date("Evaluation date", default=today_str())
    entry = build_evaluation(scores, comments, eval_date)
    print(f"\n  Result: {format_score(entry['weighted_score'])} / 100  ->  {level_label(entry['level'])}")
    if not ask_yes_no("Save this evaluation?", default=True):
        raise Cancelled()
    person["evaluation_history"].append(entry)
    save_database(db)
    print("\n✔ Evaluation saved (previous evaluations were kept). Dashboard updated.")
    if len(person["evaluation_history"]) >= 2:
        print_comparison(person)


def add_person(db):
    header("Add a person")
    name = ask_text("Full name or preferred identifier", required=True)
    duplicates = find_duplicates(db, name)
    if duplicates:
        print("\n  Someone with the same name is already registered:")
        print_people_table(duplicates, numbered=False)
        if not ask_yes_no("Register another person with this name anyway?", default=False):
            raise Cancelled()
    registration_date = ask_date("Date of registration", required=True, default=today_str())
    info = blank_info()
    info["meeting_place"] = ask_text("Place where you first met")
    info["meeting_context"] = ask_text("Context of the meeting (school, club, online, event...)")
    info["first_meeting_date"] = ask_date("Date of first meeting")
    info["relationship_description"] = ask_text("Current relationship description")
    info["shared_interests"] = ask_list("Shared interests")
    info["additional_information"] = ask_text("Additional observations")
    info["notes"] = ask_text("Free-form notes")

    person = new_person_record(db, name, registration_date, info)
    db["people"].append(person)
    save_database(db)
    print(f"\n✔ {name} was added (ID {person['id']}). Dashboard updated.")
    try:
        if ask_yes_no("Evaluate this person now?", default=False):
            run_evaluation(db, person)
    except Cancelled:
        print("\nEvaluation skipped. The person was saved without an evaluation.")


def evaluate_person(db):
    header("Evaluate a person")
    person = select_person(db, "evaluate")
    if person is None:
        return
    count = len(person["evaluation_history"])
    if count:
        print(f"\n  {person['name']} already has {count} evaluation(s). A new dated entry will be added.")
    run_evaluation(db, person)


def update_relationship_evaluation(db):
    header("Update relationship evaluation")
    evaluated = [p for p in db["people"] if p["evaluation_history"]]
    if not evaluated:
        print("\nNobody has been evaluated yet. Use option 2 first.")
        return
    person = select_person(db, "re-evaluate", evaluated)
    if person is None:
        return
    print("\n  Previous evaluations are never overwritten: a new dated entry is added")
    print("  and compared with the previous one.")
    run_evaluation(db, person)


def edit_field(db, person, key, label, kind, current):
    """Ask for a new value of one field and return it (or `current` if kept)."""
    if kind == "name":
        new = ask_text(label, required=True, current=current)
        if normalize_name(new) != normalize_name(current) and find_duplicates(db, new, person["id"]):
            if not ask_yes_no("Someone else already has this name. Use it anyway?", default=False):
                return current
        return new
    if kind == "date_required":
        return ask_date(label, required=True, current=current)
    if kind == "date":
        return ask_date(label, current=current)
    if kind == "list":
        return ask_list(label, current=current)
    return ask_text(label, current=current)


def update_personal_information(db):
    header("Update personal information")
    person = select_person(db, "edit")
    if person is None:
        return
    # Work on a copy: nothing changes in the database until the user saves.
    working = {key: copy.deepcopy(get_field(person, key)) for key, _l, _k in PERSONAL_FIELDS}
    while True:
        print(f"\n  Editing: {person['name']}  (evaluation history is never modified here)")
        for number, (key, label, _kind) in enumerate(PERSONAL_FIELDS, start=1):
            print(f"  {number}. {label:<34}{display_value(working[key])}")
        print("  S. Save changes        Q. Discard changes and go back")
        choice = ask("Field number, S or Q").lower()
        if choice == "q":
            raise Cancelled()
        if choice == "s":
            if all(working[key] == get_field(person, key) for key, _l, _k in PERSONAL_FIELDS):
                print("\nNo changes to save.")
                return
            for key, value in working.items():
                set_field(person, key, value)
            save_database(db)
            print("\n✔ Personal information updated. Dashboard updated.")
            return
        if not choice.isdigit() or not 1 <= int(choice) <= len(PERSONAL_FIELDS):
            print("  Invalid choice.")
            continue
        key, label, kind = PERSONAL_FIELDS[int(choice) - 1]
        working[key] = edit_field(db, person, key, label, kind, working[key])


def delete_person(db):
    header("Delete a person")
    person = select_person(db, "delete")
    if person is None:
        return
    print(f"\n  You are about to delete: {person['name']} (ID {person['id']})")
    print(f"  This also removes their {len(person['evaluation_history'])} saved evaluation(s).")
    print("  A backup copy of the database is made automatically before deleting.")
    if ask("Type DELETE (in capitals) to confirm, anything else cancels") != "DELETE":
        raise Cancelled()
    db["people"] = [p for p in db["people"] if p["id"] != person["id"]]
    backup = save_database(db)
    print(f"\n✔ {person['name']} was deleted. Dashboard updated.")
    if backup:
        print(f"  Backup of the previous database: backups/{backup.name}")


def display_all_people(db):
    header("All registered people")
    if not db["people"]:
        print("\nNo one is registered yet.")
        return
    print_people_table(ordered_people(db))
    print(f"\n  {len(db['people'])} people registered.")


def display_profile(db):
    header("Individual profile")
    person = select_person(db, "view")
    if person is not None:
        print_profile(person)


def display_statistics(db):
    header("Statistics")
    if not db["people"]:
        print("\nNo data yet.")
        return
    stats = compute_statistics(db)
    print(f"\n  Registered people:        {stats['total']}")
    print(f"  Evaluated / not yet:      {stats['evaluated']} / {stats['not_evaluated']}")
    print(f"  Evaluations recorded:     {stats['total_evaluations']}")
    print(f"  Last database update:     {db.get('last_update') or '-'}")
    print("\n  People per level (current evaluation):")
    for level in sorted(LEVELS, reverse=True):
        count = stats["level_counts"][level]
        print(f"    {level_label(level):<24}{count:>4}  {'█' * min(count, 40)}")
    if stats["evaluated"]:
        print(f"\n  Average current score:    {format_score(stats['average'])} / 100")
        print(f"  Highest:                  {stats['best'][0]} ({format_score(stats['best'][1])})")
        print(f"  Lowest:                   {stats['worst'][0]} ({format_score(stats['worst'][1])})")
        print("\n  Average score per criterion (0-5):")
        for key, label, weight, _q in CRITERIA:
            print(f"    {label:<16}{weight:>3}%   {stats['criteria_average'][key]:g}")
        trends = stats["trends"]
        print(f"\n  Trends (people with 2+ evaluations): ▲ {trends['Improving']} improving, "
              f"► {trends['Stable']} stable, ▼ {trends['Declining']} declining")
    if stats["top_contexts"]:
        print("\n  Most common meeting contexts:")
        for label, count in stats["top_contexts"]:
            print(f"    {truncate(label, 30):<32}{count}")


def export_dashboard(db):
    header("Export / update Obsidian dashboard")
    path = write_dashboard(db)
    print(f"\n✔ Dashboard written to: {path}")


# --------------------------------------------------------------------------
# Main loop
# --------------------------------------------------------------------------
MENU = [
    ("1", "Add a person", add_person),
    ("2", "Evaluate a person", evaluate_person),
    ("3", "Update personal information", update_personal_information),
    ("4", "Update relationship evaluation", update_relationship_evaluation),
    ("5", "Delete a person", delete_person),
    ("6", "Display all registered people", display_all_people),
    ("7", "Display an individual profile", display_profile),
    ("8", "Display statistics", display_statistics),
    ("9", "Export/update Obsidian dashboard", export_dashboard),
    ("10", "Exit", None),
]


def print_menu(db):
    print("\n" + LINE)
    print("  SOCIAL ARCHITECTURE")
    print("  Organise and reflect on your social relationships")
    print(LINE)
    print(f"  People registered: {len(db['people'])}\n")
    for number, label, _action in MENU:
        print(f"  {number:>2}. {label}")


def run_action(action, db):
    """Run one menu action; a failure never leaves half-modified data behind."""
    try:
        action(db)
    except Cancelled:
        print("\nOperation cancelled. Nothing was changed.")
    except Exception as error:  # noqa: BLE001 - keep the program alive
        print(f"\nAn error occurred: {error}")
        print("Reloading the database from disk so nothing stays half-modified.")
        fresh = load_database()
        db.clear()
        db.update(fresh)


def configure_console():
    """Use UTF-8 for output when possible (symbols such as ▲ and █)."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    configure_console()
    db = load_database()
    refresh_dashboard(db)
    actions = {number: action for number, _label, action in MENU if action}
    while True:
        print_menu(db)
        try:
            choice = input("\nChoose an option (1-10): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break
        if choice == "10":
            print("\nGoodbye! Your data is saved in social_database.json.")
            break
        if choice not in actions:
            print("\nPlease enter a number between 1 and 10.")
            continue
        run_action(actions[choice], db)
        pause()


if __name__ == "__main__":
    main()