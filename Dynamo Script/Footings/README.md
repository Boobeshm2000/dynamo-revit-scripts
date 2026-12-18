# Universal Footings for Dynamo

Open `Universal Footings.dyn` in Dynamo for Revit and use CPython3 with Manual run. `footings_universal.py` contains the same code for an existing Python node.

## Start a project

1. Copy this folder for the project. Load a rectangular, non-hosted, level-based Structural Foundations family in Revit. Its length, width and depth must be writable type parameters.
2. Edit `project_settings.json`. Set a unique, stable `project_key`, the exact `family_name`, `seed_type` and the three parameter names. Leave `mode` as `preview`.
3. Fill `footing_schedule.csv` with the project's schedule. Use millimeters for all dimensions. Use one unique mark per row. Pad, rectangular and isolated are supported for rectangular pads.
4. Choose a placement source as described below. Connect the settings JSON File Path to Python IN[0], connect OUT to Watch, then Run.
5. Review the preview, including skipped locations, existing differences and proposed vertical moves. After checking the design and alignment, set `mode` to `create`, save the JSON and run again. Inspect and save the Revit model.

## Placement sources

`csv` is the default. Enter each footing in `footing_placements.csv`. X and Y are Revit internal coordinates in millimeters. Rotation is counterclockwise from internal X, with length along the rotated X axis. Set `level_name` to an existing Revit level and `bottom_offset_mm` to the signed distance from that level to the footing bottom. Replace the sample and set `verified_plan` to `yes` for checked rows.

`columns` uses Revit structural column Marks and the schedule's `column_marks` field. Use values such as `C1,C2` or `C1 TO C10`. It assumes centered pads with column rotation. Set `bottom_source` to `column_base` to use each column's Base Level and Base Offset. Set `column_centers_verified` to true after reviewing the preview. This mode does not read CAD text.

`cad_audit` uses a prepared table of CAD outlines. Set `cad_audit_csv` to a file following `cad_audit_template.csv`. Each row needs a unique outline handle, mark, center and width along CAD X/Y, in millimeters. Set status to `unique size and location match` only for checked matches. The script aligns these coordinates with rectangular polylines in one linked CAD file. If multiple links exist, set `cad_link_id` to the Revit element ID. Set `cad_alignment_verified` to true after checking alignment. This requires a prepared audit and does not extract DWG text. For `column_base`, exactly one structural column center must lie inside each pad.

For CSV placement with `column_base`, supply a unique `column_mark` in each placement row. Use `offset` for explicit level offsets. To use a scheduled AMSL elevation, first establish the level's AMSL datum and calculate the signed offset in millimeters.

## Scope

Combined, strip, stepped and raft foundations and reinforcement require separate workflows. No footing is created for an unmatched column when the column base is the elevation source. Review skipped items before creating. Column base as footing bottom is a design choice that must match the structural drawings.

The script checks managed footings using their Comments identity. To apply reviewed vertical moves in Create mode, set `allow_vertical_updates` to true. It preserves other existing foundations and stops creation for conflicting geometry. Use a copy of the model for the first run. The graph has not been verified inside Revit.
