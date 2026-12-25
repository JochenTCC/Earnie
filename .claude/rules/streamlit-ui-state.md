---
description: Prevent Streamlit stale UI after add/remove/edit — session_state, select, dual keys
paths:
  - "ui/**/*.py"
  - "app.py"
  - "tests/test_*planning*.py"
  - "tests/test_*house_config*.py"
  - "tests/test_*scenario*.py"
---

# Streamlit UI State (stale after edits)

Before implementing or finishing any Streamlit editor/select/form change, run this checklist. Prefer existing helpers over new ad-hoc session logic.

## Pre-change checklist

1. **Add entity** — After create, select jumps to the new id: set `_SESSION_SELECT_PENDING_KEY`, update the file stamp, clear the sync key, `st.rerun()`; the next run applies the pending value **before** the selectbox. `index=` alone does nothing once the widget key exists. Reference: `ui/planning_pv_form.py`, `ui/planning_battery_form.py`.
2. **Remove entity** — After delete, select moves to a valid option (`— neu —` or another id); form fields must not keep deleted payload.
3. **Rename (Bezeichnung)** — Closed selectbox shows the new label. Use `ui/label_select.py` (options = Bezeichnung). Do **not** use stable IDs + `format_func`: Streamlit keeps the old text in the closed dropdown.
4. **Disk ↔ widgets** — On scope/file/page change, reseed via `_sync_*_session` + `*_widget_state_missing`. Do not leave empty/default widgets when disk still has data.
5. **Dual keys** — Path/value store key ≠ widget `key` → use pending sync (`queue_csv_path_update` / `apply_csv_path_pending` pattern). Never write a widget key after that widget already ran in the same script run; set pending + `st.rerun()`. Bump an uploader nonce when an uploader must remount.
6. **Sibling editors** — If changing PV add/remove/select sync, check the same pattern for battery, Verbraucher, scenarios.

## Project patterns (reuse)

| Concern | Prefer |
|--------|--------|
| Entity select + labels | `label_select_choices`, `align_label_select_session`, `resolve_label_select` |
| Scope / file / nav reseed | `_SESSION_SYNC_KEY`, `_SESSION_FILE_STAMP_KEY`, `*_widget_state_missing` |
| Post-save / post-delete select | `_SESSION_SELECT_PENDING_KEY` then `_apply_pending_*` before the selectbox |
| Auto-save refresh | `auto_persist` then `st.rerun()` when UI must reflect disk |
| CSV path widgets | `ui/house_config_io.py` pending helpers |

## Fragments & dialogs

- Widgets that mutate session state belong **inside** the fragment that owns them (`StreamlitFragmentWidgetsNotAllowedOutsideError`).
- Inside `@st.dialog`: avoid relying on `st.download_button` + dismiss in one click; save → `st.rerun()` → download on main page if needed (`ui/chart_debug_capture.py`).

## Done when

Mentally (or in tests) cover: **add → stays on new**, **remove → no ghost fields**, **rename → select label updates**, **navigate away/back → fields reseed from disk**. Test patterns: `tests/test_planning_editors.py`, skill `streamlit-apptest`.
