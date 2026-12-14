# Social Architecture

A lightweight, fully local Python command-line application to organise and reflect on your social relationships, spot mutually supportive ones, and watch how they evolve over time.

- Runs entirely in the terminal (Python 3.8+), standard library only.
- JSON file as database, with automatic backups and safe (atomic) writes.
- Automatically generates a Markdown dashboard for Obsidian.
- No network access, no API, no cloud. Your data never leaves your computer.

> Levels and scores are personal organisational indicators, not objective measures of human worth.

## Installation

1. Install Python 3.8 or newer (https://www.python.org/downloads/).
2. Put the files in a folder named `Social_Architecture/`:

```
Social_Architecture/
├── main.py
├── test_social_architecture.py   (optional tests)
├── README.md
├── social_database.json          (created on first run)
├── backups/                      (created automatically)
└── Obsidian/
    └── Social Architecture.md    (generated automatically)
```

No `pip install` is needed.

## Running

```
cd Social_Architecture
python main.py        # on macOS/Linux you may need: python3 main.py
```

Type `:q` at any prompt to cancel the current operation. Nothing is modified when you cancel.

## Menu

| # | Option | What it does |
|---|---|---|
| 1 | Add a person | Registers someone. Only the name and registration date are required. |
| 2 | Evaluate a person | Scores someone on six criteria and **adds** an entry to their history. |
| 3 | Update personal information | Edits any personal field. Changes are saved only when you choose S. History is never touched. |
| 4 | Update relationship evaluation | Re-evaluates someone already evaluated: previous scores are suggested, a **new dated entry is added**, then compared with the previous one. |
| 5 | Delete a person | Requires typing `DELETE`. A backup is made first. |
| 6 | Display all registered people | Table with level, score, number of evaluations and trend. |
| 7 | Display an individual profile | Details, criteria, full history, comparison with the previous evaluation, trend. |
| 8 | Display statistics | Totals, people per level, averages, trends, meeting contexts. |
| 9 | Export/update Obsidian dashboard | Regenerates the Markdown file (also done after every change). |
| 10 | Exit | |

Options 2 and 4 both append to the history and never overwrite anything. Option 4 only lists people who already have an evaluation and pre-fills their last scores.

## Evaluation system

Six criteria, each rated from 0 to 5, based on observed behavior rather than assumptions:

| Criterion | Weight |
|---|---:|
| Positivity | 15% |
| Ambition | 15% |
| Reciprocity | 25% |
| Loyalty | 20% |
| Respect | 15% |
| Mutual Growth | 10% |

`Score = (sum of criterion_score × criterion_weight) / 5`, giving 0 to 100 (weights are written as whole percentages).

Example: scores 4, 5, 3, 4, 5, 4 give (60 + 75 + 75 + 80 + 75 + 40) / 5 = **81**.

| Score | Level |
|---|---|
| 0–19 | Level 0 — Acquaintance |
| 20–39 | Level 1 — Contact |
| 40–59 | Level 2 — Companion |
| 60–74 | Level 3 — Friend |
| 75–89 | Level 4 — Close Friend |
| 90–100 | Level 5 — Inner Circle |

### History and trends

Every evaluation is appended with its date, six scores, weighted score, level and optional comment. You can back-date an evaluation (never into the future). Trends compare the latest evaluation with the previous one: a change of 2 points or more is "Improving" or "Declining", otherwise "Stable". The comparison also lists which criteria went up or down.

## Database structure (`social_database.json`)

```json
{
  "last_update": "2026-12-13 14:02",
  "people": [
    {
      "id": "p_1a2b3c4d",
      "name": "Person A",
      "registration_date": "2026-12-13",
      "personal_information": {
        "meeting_place": "LSED",
        "meeting_context": "School",
        "first_meeting_date": "",
        "shared_interests": [],
        "relationship_description": "",
        "additional_information": "",
        "notes": ""
      },
      "evaluation_history": [
        {
          "date": "2026-12-13",
          "scores": {
            "positivity": 4, "ambition": 5, "reciprocity": 3,
            "loyalty": 4, "respect": 5, "mutual_growth": 4
          },
          "weighted_score": 81,
          "level": 4,
          "comments": ""
        }
      ]
    }
  ]
}
```

People are identified by their unique `id`, never by name. Two people may share a name after you confirm the duplicate warning.

## Obsidian integration

The file `Obsidian/Social Architecture.md` is regenerated after every change. It contains:

1. **Global Dashboard**: totals, people per level (table and pie chart), averages, trends, latest update.
2. **Global Overview**: people grouped by level, best score first, with links to their profile.
3. **Individual Profiles**: one section per person with personal information, criteria breakdown, history table and, from two evaluations on, a Mermaid line chart.

To use it, either open the `Obsidian/` folder as a vault, or copy or symlink `Social Architecture.md` into an existing vault. Do not edit the file by hand: it is overwritten. Mermaid `xychart-beta` charts need a recent Obsidian version.

## Data safety

- Input validation on every prompt, plus validation of the JSON file when loaded.
- Duplicate-name detection, unique IDs.
- A timestamped copy of the database is saved in `backups/` before every modification (the 100 most recent are kept).
- Files are written to a temporary file, then atomically moved into place, so a crash cannot leave a half-written database.
- Missing or corrupted database: the app offers to restore the latest valid backup or start fresh. A damaged file is renamed `social_database.corrupted_<date>.json`, never deleted.
- Deleting a person requires typing `DELETE`.
- Editing personal information never touches the evaluation history.

## Tests

```
python -m unittest -v
```

`test_social_architecture.py` uses a temporary folder and never touches your real data. It covers the score formula, levels, history, persistence, backups, corrupted and missing databases, deletion, the Markdown dashboard and the main add / evaluate / edit flows.

Manual checklist for the menu: add 2 people, evaluate one twice, edit a field, view the profile and statistics, delete one, then open `Obsidian/Social Architecture.md`.