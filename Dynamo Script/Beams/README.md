# Create beams from an open CAD drawing

Use `Create Beams from CAD.dyn` in Dynamo for Revit with CPython3 and Manual run. Connect a File Path node containing `project_settings.json` to IN[0] and a Watch node to OUT.

Open the source DWG in AutoCAD and link the same DWG into the active Revit project. Open the target structural plan in Revit and enable Crop View around the intended plan. On Run, the Python node reads text and line entities from AutoCAD, identifies beam marks and nearby size labels, pairs parallel beam edges, finds the linked CAD instance, checks its placement against Revit geometry, and creates Structural Framing instances when `mode` is `create`. Only beam midpoints inside the active plan crop are included.

The graph starts in `preview`. Review the proposed beam count, conflicts and CAD alignment in Watch, then change `mode` to `create` and Run again. Beam instances receive stable IDs from CAD text handles so repeated runs identify prior work. Generated inputs appear beside the settings file as `beam_cad.txt`, `beam_schedule.csv`, `beam_placements_cad.csv` and `beam_review.csv`.

The settings file selects a loaded rectangular Structural Framing family and seed type. Set its writable width and depth type parameter names. The active Revit plan supplies the reference level and its elevation. The default offset is zero. `cad_units_to_mm` is 1 for millimeter drawings, 25.4 for inch drawings and 304.8 for foot drawings. If the DWG contains several beam layers, set `edge_layers` to one layer and `cad_beam_edge_layer` to the same name. Set `text_layers` if unrelated text causes ambiguous matches.

Each accepted beam needs a distinct mark, a nearby size label such as `(400X700)` and a unique pair of straight parallel edges with spacing equal to the written width. The tool writes other labels to `beam_review.csv`. A beam drawn only as a centerline, in nested CAD blocks, or with no size label needs review. If a DWG contains several plan elevations, crop the active Revit view to one plan before Create and run again in each plan.

The existing Dynamo creation code checks managed beams and stops if they differ. It does not save the Revit model automatically. The AutoCAD reader and Revit creation have not yet been run together in a live Revit session. The preparation step was checked against the 10008 drawing and produced 401 unique beam candidates, including B212.

## Changes in this version

- Beam creation now picks the Level overload of `NewFamilyInstance` with `.Overloads` (newer Dynamo / pythonnet 3) and falls back to `.__overloads__` (older Dynamo). The old call only worked in older Dynamo and is the likely cause of "cannot be created without a valid reference level" style errors.
- The linked CAD is now found by its file name (`CADLinkType` name). Before, an empty name could make the link search return nothing.
- CAD polylines (LWPOLYLINE) are read as beam edges in AutoCAD (`extract_open_cad.ps1`, `export_beam_cad.lsp`) and in the linked CAD alignment check. Beams drawn as polylines were ignored before.
- MTEXT format codes such as `\A1;` or `{ }` are removed from labels and size text before matching.
- `prepare_beams.py` no longer needs `text_layers` / `edge_layers` in the settings file. Empty lists mean "use every text layer" and "use layers whose name contains BEAM or FRAM".
- AutoCAD extraction timeout raised from 3 to 15 minutes for big drawings.
- `project_settings.json` now lists every setting the scripts read. Leave `text_layers`, `edge_layers` and `cad_beam_edge_layer` empty to detect them automatically.

Tested here: `prepare_beams.py` on synthetic AutoCAD export data (two beams, one with MTEXT codes, one rotated 90 degrees): both beams were prepared and nothing went to review. Not tested here: the AutoCAD read (needs AutoCAD) and the Revit creation (needs a live Revit with the DWG linked).
