"""Dynamo CPython3: rectangular pad foundations from schedule and verified plan points."""
import csv
import json
import math
import os
import re
from collections import Counter
import clr
clr.AddReference('RevitAPI')
clr.AddReference('RevitServices')
clr.AddReference('System.Windows.Forms')
from Autodesk.Revit import DB
from Autodesk.Revit.DB.Structure import StructuralType
from RevitServices.Persistence import DocumentManager
from RevitServices.Transactions import TransactionManager
from System.Windows.Forms import OpenFileDialog, DialogResult, MessageBox


def read_csv(path, required):
    with open(path, 'r', encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not set(required).issubset(reader.fieldnames or []):
            raise ValueError('Missing CSV headings in ' + path + ': ' + ', '.join(required))
        return [{k: (v or '').strip() for k, v in row.items() if k}
                for row in reader if any(row.values())]


def number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('Non-finite number: ' + str(value))
    return result


def name(element):
    # Read type names through their parameter to avoid Python.NET's inherited
    # ElementType.Name descriptor. Levels expose Name on the instance directly.
    if isinstance(element, DB.ElementType):
        p = element.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
        if p is None or not p.AsString():
            raise ValueError('Element type has no readable name: ' + element.Id.ToString())
        return p.AsString()
    return element.Name


def parameter(element, caption):
    matches = list(element.GetParameters(caption))
    if len(matches) != 1:
        raise ValueError('Parameter must be unique: ' + caption)
    p = matches[0]
    if p.StorageType != DB.StorageType.Double or p.Definition.GetDataType() != DB.SpecTypeId.Length:
        raise ValueError('Expected a length parameter: ' + caption)
    return p


def cad_alignment(doc, rows, config):
    links = [e for e in DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance)
             if e.IsLinked and (not config.get('cad_link_id') or e.Id.ToString() == str(config['cad_link_id']))]
    if len(links) != 1:
        return None, {'status': 'Select one CAD link using cad_link_id',
                      'links': [e.Id.ToString() for e in links]}
    link = links[0]
    centers = []
    def walk(geometry):
        for g in geometry:
            if isinstance(g, DB.GeometryInstance):
                walk(g.GetInstanceGeometry())
            elif isinstance(g, DB.PolyLine):
                pts = list(g.GetCoordinates())
                if len(pts) == 5 and pts[0].DistanceTo(pts[-1])*304.8 < 1:
                    pts = pts[:-1]
                if len(pts) != 4:
                    continue
                a,b,c,d = pts
                u,v = b.Subtract(a),d.Subtract(a)
                if min(u.GetLength(),v.GetLength()) < 1e-6:
                    continue
                if abs(u.Normalize().DotProduct(v.Normalize())) > 0.001 or a.Add(u).Add(v).DistanceTo(c)*304.8 > 2:
                    continue
                center = a.Add(c).Multiply(0.5)
                centers.append((center.X*304.8,center.Y*304.8,
                                sorted([u.GetLength()*304.8,v.GetLength()*304.8])))
    walk(link.get_Geometry(DB.Options()))
    basis = link.GetTotalTransform().BasisX
    angle = math.atan2(basis.Y,basis.X)
    co,si = math.cos(angle),math.sin(angle)
    source = [(co*number(r['cad_center_x'])-si*number(r['cad_center_y']),
               si*number(r['cad_center_x'])+co*number(r['cad_center_y']),
               sorted([number(r['cad_width_x']),number(r['cad_width_y'])])) for r in rows]
    votes = Counter()
    for x,y,size in source:
        for xx,yy,ss in centers:
            if max(abs(size[i]-ss[i]) for i in (0,1)) <= 3:
                votes[(round((xx-x)/5),round((yy-y)/5))] += 1
    if not votes:
        return None, {'status':'No matching rectangular CAD polylines found', 'rectangles':len(centers)}
    # Score distinct translations against all centers, allowing for rounding at bin boundaries.
    candidates = []
    for (ix,iy), count in votes.most_common(20):
        tx,ty = ix*5.0,iy*5.0
        hits = []
        for x,y,size in source:
            for xx,yy,ss in centers:
                if abs(xx-x-tx) <= 5 and abs(yy-y-ty) <= 5 and max(abs(size[i]-ss[i]) for i in (0,1)) <= 3:
                    hits.append((xx-x,yy-y))
                    break
        if hits:
            tx,ty = sum(t[0] for t in hits)/len(hits),sum(t[1] for t in hits)/len(hits)
        candidates.append((len(hits),tx,ty))
    candidates.sort(reverse=True)
    score,tx,ty = candidates[0]
    rival = max([n for n,x,y in candidates[1:] if math.hypot(x-tx,y-ty)>10] or [0])
    if score < 3 or rival >= score*0.8 or score < len(rows)*0.8:
        return None, {'status':'CAD alignment needs review','matched':score,'total':len(rows),'rival_matches':rival}
    return (co,si,tx,ty,angle), {'matched':score,'total':len(rows)}


def run():
    path = IN[0] if IN and IN[0] else None
    if not path:
        dialog = OpenFileDialog()
        dialog.Title = 'Select footing project settings JSON'
        dialog.Filter = 'JSON settings (*.json)|*.json'
        try:
            if dialog.ShowDialog() != DialogResult.OK:
                return {'status': 'Canceled'}
            path = dialog.FileName
        finally:
            dialog.Dispose()
    with open(str(path), encoding='utf-8-sig') as stream:
        config = json.load(stream)
    root = os.path.dirname(os.path.abspath(str(path)))
    if config.get('schema_version') != 1:
        raise ValueError('Expected schema_version 1.')
    if config.get('coordinate_system') != 'revit_internal_mm':
        raise ValueError('Placement coordinates must be registered to Revit internal coordinates in mm.')
    project = config['project_key'].strip()
    if not project or '|' in project:
        raise ValueError('Supply a stable project_key without |.')
    mode = config.get('mode', 'preview')
    if mode not in ('preview', 'create'):
        raise ValueError('mode must be preview or create.')
    schedule = read_csv(os.path.join(root, config['schedule_csv']),
                        ['footing_mark', 'length_mm', 'breadth_mm', 'depth_mm'])
    source = config.get('placement_source')
    if source in ('columns', 'cad_audit'):
        points = []
    else:
        points = read_csv(os.path.join(root, config['placements_csv']),
                         ['placement_id', 'footing_mark', 'x_mm', 'y_mm', 'rotation_deg',
                          'level_name', 'bottom_offset_mm', 'verified_plan'])
    unverified = [r['placement_id'] for r in points if r['verified_plan'].lower() != 'yes']
    if unverified:
        return {'status': 'Placement table needs verified plan locations',
                'file': os.path.join(root, config['placements_csv']),
                'unverified_ids': unverified,
                'action': 'Replace example rows with actual footing centers, levels and offsets. Set verified_plan to yes after checking each location.'}
    doc = DocumentManager.Instance.CurrentDBDocument
    if doc is None or doc.IsFamilyDocument or doc.IsReadOnly:
        raise ValueError('Open an editable Revit project.')
    if source == 'cad_audit':
        audit = read_csv(os.path.join(root, config['cad_audit_csv']),
                         ['footing_mark','status','cad_outline_handle','cad_center_x',
                          'cad_center_y','cad_width_x','cad_width_y'])
        valid = [r for r in audit if r['status'] == 'unique size and location match']
        if mode == 'create' and not config.get('cad_alignment_verified', False):
            return {'status': 'Preview and verify CAD alignment before enabling creation'}
        if len(valid) < 2:
            return {'status': 'At least two matched CAD outlines are required'}
        alignment, detail = cad_alignment(doc, valid, config)
        if alignment is None:
            return detail
        co, si, tx, ty, angle = alignment
        for r in valid:
            x, y = number(r['cad_center_x']), number(r['cad_center_y'])
            points.append({'placement_id': 'CAD-'+r['cad_outline_handle'], 'footing_mark':r['footing_mark'],
                'x_mm':str(tx+co*x-si*y), 'y_mm':str(ty+si*x+co*y),
                'rotation_deg':str(math.degrees(angle)+(0 if number(r['cad_width_x']) >= number(r['cad_width_y']) else 90)),
                'verified_plan':'yes', 'column_mark':'', 'level_name':'', 'bottom_offset_mm':''})
    if config.get('placement_source') == 'columns':
        mapping = {}
        for row in schedule:
            if row.get('footing_type', 'Pad').lower() != 'pad':
                continue
            text = row.get('column_marks', '').upper()
            marks = set()
            def expand(match):
                start, end = int(match.group(1)), int(match.group(2))
                if end < start or end-start > 10000:
                    raise ValueError('Invalid column range: ' + match.group(0))
                marks.update('C'+str(n) for n in range(start, end+1))
                return ' '
            remaining = re.sub(r'C(\d+)\s*(?:TO|-)\s*C(\d+)', expand, text)
            marks.update('C'+n for n in re.findall(r'\bC(\d+)\b', remaining))
            for mark in marks:
                mapping.setdefault(mark, set()).add(row['footing_mark'])
        issues = []
        column_samples = []
        column_count = 0
        for col in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_StructuralColumns).WhereElementIsNotElementType():
            column_count += 1
            p = col.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
            mark = (p.AsString() or '').strip().upper() if p else ''
            if len(column_samples) < 30:
                symbol = doc.GetElement(col.GetTypeId())
                type_mark = symbol.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_MARK) if symbol else None
                comments = col.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                column_samples.append({'id': col.Id.ToString(), 'mark': mark,
                    'type_mark': type_mark.AsString() if type_mark else '',
                    'comments': comments.AsString() if comments else '',
                    'category': col.Category.Name if col.Category else ''})
            if mark not in mapping:
                continue
            if len(mapping[mark]) != 1:
                issues.append('Ambiguous schedule for ' + mark)
                continue
            loc = col.Location
            if not isinstance(loc, DB.LocationPoint):
                issues.append('No point location for ' + mark)
                continue
            points.append({'placement_id': mark, 'column_mark': mark,
                           'footing_mark': next(iter(mapping[mark])),
                           'x_mm': str(loc.Point.X*304.8), 'y_mm': str(loc.Point.Y*304.8),
                           'rotation_deg': str(math.degrees(loc.Rotation)),
                           'level_name': '', 'bottom_offset_mm': '', 'verified_plan': 'yes'})
        if issues or not points:
            return {'status': 'Column matching needs review', 'issues': issues,
                    'structural_column_count': column_count, 'column_samples': column_samples,
                    'schedule_column_mark_count': len(mapping),
                    'matched_count': len(points), 'action': 'Column Mark must contain the schedule column number, such as C62.'}
        ids = [r['column_mark'] for r in points]
        if len(ids) != len(set(ids)):
            return {'status': 'Duplicate column Marks; resolve before placement'}
        if mode == 'create' and not config.get('column_centers_verified', False):
            return {'status': 'Review preview and verify footing centers and rotations first'}
    levels = {name(x): x for x in DB.FilteredElementCollector(doc).OfClass(DB.Level)}
    symbols = list(DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
                   .OfCategory(DB.BuiltInCategory.OST_StructuralFoundation))
    seeds = [s for s in symbols if s.FamilyName == config['family_name'] and name(s) == config['seed_type']]
    if len(seeds) != 1:
        available = sorted(set('{} / {}'.format(s.FamilyName, name(s)) for s in symbols))
        return {'status': 'Foundation family or seed type not matched',
                'requested': '{} / {}'.format(config.get('family_name'), config.get('seed_type')),
                'loaded_foundation_types': available,
                'action': 'Set family_name and seed_type in the settings JSON to a loaded rectangular pad type. Load a suitable family if the list is empty.'}
    seed = seeds[0]
    if seed.Family.FamilyPlacementType != DB.FamilyPlacementType.OneLevelBased:
        raise ValueError('Use a non-hosted, one-level-based isolated foundation family.')
    captions = [config['parameters'][key] for key in ('length', 'breadth', 'depth')]
    if len(set(captions)) != 3:
        raise ValueError('Three distinct type dimension parameters are required.')
    available_dimensions = []
    for p in seed.Parameters:
        if p.StorageType == DB.StorageType.Double and p.Definition.GetDataType() == DB.SpecTypeId.Length:
            available_dimensions.append({'name': p.Definition.Name, 'read_only': p.IsReadOnly,
                                         'value_mm': p.AsDouble() * 304.8})
    try:
        for caption in captions:
            if parameter(seed, caption).IsReadOnly:
                raise ValueError('Seed type dimension is read-only: ' + caption)
    except ValueError as exc:
        return {'status': str(exc), 'family': seed.FamilyName, 'type': name(seed),
                'available_length_parameters': sorted(available_dimensions, key=lambda x: x['name']),
                'action': 'Set the length, breadth and depth parameter names in the settings JSON.'}
    table = {}
    excluded_marks = set()
    expanded_schedule = []
    for row in schedule:
        for mark in (m.strip() for m in row['footing_mark'].split(',')):
            expanded_schedule.append(dict(row, footing_mark=mark))
    for row in expanded_schedule:
        mark = row['footing_mark']
        if not mark or mark in table:
            raise ValueError('Empty or duplicate schedule mark: ' + mark)
        if row.get('footing_type', 'Pad').lower() not in ('pad', 'rectangular', 'isolated'):
            if source in ('columns', 'cad_audit'):
                excluded_marks.add(mark)
                continue
            raise ValueError('Unsupported shape for ' + mark + '. Use a separate engineered family workflow.')
        dims = [number(row[k]) / 304.8 for k in ('length_mm', 'breadth_mm', 'depth_mm')]
        if min(dims) <= 0:
            raise ValueError('Dimensions must be positive: ' + mark)
        table[mark] = (row, dims)
    existing = list(DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_StructuralFoundation)
                    .WhereElementIsNotElementType())
    tags = {}
    for e in existing:
        p = e.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        tag = (p.AsString() or '').split('\n')[0] if p else ''
        if tag.startswith('FOOTING|' + project + '|'):
            if tag in tags:
                raise ValueError('Duplicate managed placement identity: ' + tag)
            tags[tag] = e
    tol = 1.0 / 304.8
    column_base_mode = config.get('bottom_source', 'offset') == 'column_base'
    columns = {}
    if column_base_mode:
        for col in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_StructuralColumns).WhereElementIsNotElementType():
            mark_param = col.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
            mark_value = mark_param.AsString() if mark_param else None
            if mark_value:
                columns.setdefault(mark_value.strip(), []).append(col)
    cad_columns = list(DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_StructuralColumns)
                       .WhereElementIsNotElementType()) if source == 'cad_audit' else []
    pending, skipped, seen, locations = [], [], set(), []
    unmatched = []
    unmatched_columns = []
    existing_differences = []
    vertical_moves = []
    for row in points:
        key, mark = row['placement_id'], row['footing_mark']
        if mark in excluded_marks:
            continue
        if not key or key in seen or '|' in key:
            raise ValueError('Empty, duplicate or invalid placement_id: ' + key)
        seen.add(key)
        if row['verified_plan'].lower() != 'yes':
            raise ValueError('Confirm plan-only location by setting verified_plan=yes: ' + key)
        if mark not in table:
            unmatched.append({'placement_id': key, 'footing_mark': mark})
            continue
        if column_base_mode:
            if source == 'cad_audit':
                cx, cy = number(row['x_mm'])/304.8, number(row['y_mm'])/304.8
                theta = math.radians(number(row['rotation_deg']))
                length, width = table[mark][1][:2]
                def inside_footing(c):
                    if not isinstance(c.Location, DB.LocationPoint):
                        return False
                    dx, dy = c.Location.Point.X-cx, c.Location.Point.Y-cy
                    local_x = math.cos(theta)*dx + math.sin(theta)*dy
                    local_y = -math.sin(theta)*dx + math.cos(theta)*dy
                    return abs(local_x) < length/2 and abs(local_y) < width/2
                matches = [c for c in cad_columns if inside_footing(c)]
                column_mark = key
            else:
                column_mark = row.get('column_mark', '')
                matches = columns.get(column_mark, [])
            if len(matches) != 1:
                if source == 'cad_audit':
                    distances = [math.hypot(c.Location.Point.X-cx,c.Location.Point.Y-cy)*304.8
                                 for c in cad_columns if isinstance(c.Location, DB.LocationPoint)]
                    unmatched_columns.append({'placement_id': key, 'footing_mark': mark,
                        'column_matches': len(matches), 'nearest_column_mm': min(distances) if distances else None})
                    continue
                raise ValueError('Expected one structural column with Mark {} for {}'.format(column_mark, key))
            col = matches[0]
            base = col.get_Parameter(DB.BuiltInParameter.FAMILY_BASE_LEVEL_PARAM)
            offset = col.get_Parameter(DB.BuiltInParameter.FAMILY_BASE_LEVEL_OFFSET_PARAM)
            level = doc.GetElement(base.AsElementId()) if base else None
            if not isinstance(level, DB.Level) or offset is None:
                raise ValueError('Column base level or offset unavailable: ' + column_mark)
            bottom = level.ProjectElevation + offset.AsDouble()
        else:
            if row['level_name'] not in levels:
                raise ValueError('Unknown level: ' + key)
            level = levels[row['level_name']]
            bottom = level.ProjectElevation + number(row['bottom_offset_mm']) / 304.8
        x, y = number(row['x_mm']) / 304.8, number(row['y_mm']) / 304.8
        angle = math.radians(number(row['rotation_deg']))
        data, dims = table[mark]
        tag = 'FOOTING|' + project + '|' + key
        if any(math.hypot(x-a, y-b) < tol and abs(bottom-c) < tol for a,b,c in locations):
            raise ValueError('Repeated placement center and bottom: ' + key)
        locations.append((x,y,bottom))
        signature = json.dumps([mark, x, y, bottom, angle, dims, name(level), config['family_name'], captions], separators=(',', ':'))
        comment = tag + '\n' + signature
        if tag in tags:
            e = tags[tag]
            old = e.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).AsString()
            box = e.get_BoundingBox(None)
            valid = box and abs((box.Min.X+box.Max.X)/2-x) < tol and abs((box.Min.Y+box.Max.Y)/2-y) < tol
            valid = valid and abs(box.Max.Z-box.Min.Z-dims[2]) < tol
            valid = valid and e.Symbol.FamilyName == config['family_name'] and e.LevelId == level.Id
            valid = valid and all(abs(parameter(e.Symbol,c).AsDouble()-v) < tol for c,v in zip(captions,dims))
            if isinstance(e.Location, DB.LocationPoint):
                period = math.pi/2 if abs(dims[0]-dims[1]) < tol else math.pi
                rotation_error = abs((e.Location.Rotation-angle+period/2) % period-period/2)
            else:
                rotation_error = float('inf')
            valid = valid and rotation_error < 1e-5
            if valid and abs(box.Min.Z-bottom) >= tol:
                vertical_moves.append((e.Id, bottom-box.Min.Z, key))
                continue
            if not valid:
                existing_differences.append({'placement_id':key, 'element_id':e.Id.ToString(),
                    'expected_center_mm':[x*304.8,y*304.8], 'expected_bottom_mm':bottom*304.8,
                    'actual_center_mm':[(box.Min.X+box.Max.X)*152.4,(box.Min.Y+box.Max.Y)*152.4] if box else None,
                    'actual_bottom_mm':box.Min.Z*304.8 if box else None})
                continue
            skipped.append(key)
            continue
        for e in existing:
            box = e.get_BoundingBox(None)
            if box and math.hypot((box.Min.X+box.Max.X)/2-x, (box.Min.Y+box.Max.Y)/2-y) < tol and box.Min.Z < bottom+dims[2]-tol and box.Max.Z > bottom+tol:
                raise ValueError('Existing foundation occupies placement ' + key + '. Review before creating.')
        pending.append((row, dims, level, x, y, bottom, angle, comment))
    report = {'mode': mode, 'project': doc.Title, 'new_count': len(pending), 'unchanged_ids': skipped,
              'unmatched_placements': unmatched,
              'unmatched_columns': unmatched_columns,
              'existing_differences': existing_differences,
              'proposed_vertical_moves': [{'placement_id':k, 'move_z_mm':dz*304.8} for _,dz,k in vertical_moves],
              'excluded_non_pad_marks': sorted(excluded_marks),
              'placements': [{'id':r[0]['placement_id'], 'mark':r[0]['footing_mark'], 'bottom_internal_mm':r[5]*304.8} for r in pending]}
    if mode == 'preview' or (not pending and not vertical_moves) or existing_differences:
        return report
    if vertical_moves and not config.get('allow_vertical_updates', False):
        report['status'] = 'Vertical updates require allow_vertical_updates=true after review'
        return report
    TransactionManager.Instance.ForceCloseTransaction()
    tx = DB.Transaction(doc, 'Create footings from schedule')
    tx.Start()
    created = []
    try:
        for element_id, dz, key in vertical_moves:
            DB.ElementTransformUtils.MoveElement(doc, element_id, DB.XYZ(0,0,dz))
        types = {name(s):s for s in symbols if s.Family.Id == seed.Family.Id}
        create = doc.Create.NewFamilyInstance.__overloads__[DB.XYZ, DB.FamilySymbol, DB.Level, StructuralType]
        for row, dims, level, x, y, bottom, angle, comment in pending:
            type_name = 'FS ' + project + ' ' + row['footing_mark']
            symbol = types.get(type_name)
            if symbol is None:
                symbol = seed.Duplicate(type_name)
                for caption, value in zip(captions, dims):
                    parameter(symbol, caption).Set(value)
                types[type_name] = symbol
            if any(abs(parameter(symbol,c).AsDouble()-v) > tol for c,v in zip(captions,dims)):
                raise ValueError('Type dimensions conflict: ' + type_name)
            if not symbol.IsActive:
                symbol.Activate()
            doc.Regenerate()
            point = DB.XYZ(x,y,level.ProjectElevation)
            e = create(point, symbol, level, StructuralType.Footing)
            doc.Regenerate()
            # Normalize the family instance rotation before measuring world bounds.
            if isinstance(e.Location, DB.LocationPoint):
                initial = e.Location.Rotation
                if abs(initial) > 1e-9:
                    axis = DB.Line.CreateBound(point, point.Add(DB.XYZ.BasisZ))
                    DB.ElementTransformUtils.RotateElement(doc, e.Id, axis, -initial)
                    doc.Regenerate()
            box = e.get_BoundingBox(None)
            if box is None:
                raise ValueError('Family has no measurable geometry.')
            actual = (box.Max.X-box.Min.X, box.Max.Y-box.Min.Y, box.Max.Z-box.Min.Z)
            if (abs(actual[0]-dims[1]) <= tol and abs(actual[1]-dims[0]) <= tol
                    and abs(actual[2]-dims[2]) <= tol and abs(dims[0]-dims[1]) > tol):
                center = DB.XYZ((box.Min.X+box.Max.X)/2,(box.Min.Y+box.Max.Y)/2,bottom)
                axis = DB.Line.CreateBound(center, center.Add(DB.XYZ.BasisZ))
                DB.ElementTransformUtils.RotateElement(doc, e.Id, axis, math.pi/2)
                doc.Regenerate()
                box = e.get_BoundingBox(None)
                actual = (box.Max.X-box.Min.X, box.Max.Y-box.Min.Y, box.Max.Z-box.Min.Z)
            if any(abs(a-b) > tol for a,b in zip(actual,dims)):
                detail = {'status':'Family geometry differs from schedule; transaction rolled back',
                          'placement_id':row['placement_id'], 'type':type_name,
                          'expected_xyz_mm':[v*304.8 for v in dims],
                          'measured_xyz_mm':[v*304.8 for v in actual], 'parameters':captions}
                tx.RollBack()
                return detail
            DB.ElementTransformUtils.MoveElement(doc,e.Id,DB.XYZ(x-(box.Min.X+box.Max.X)/2,y-(box.Min.Y+box.Max.Y)/2,bottom-box.Min.Z))
            if abs(angle) > 1e-9:
                axis = DB.Line.CreateBound(DB.XYZ(x,y,bottom),DB.XYZ(x,y,bottom+1))
                DB.ElementTransformUtils.RotateElement(doc,e.Id,axis,angle)
            e.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK).Set(row['placement_id'])
            e.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set(comment)
            doc.Regenerate()
            box = e.get_BoundingBox(None)
            if abs(box.Min.Z-bottom) > tol or abs(box.Max.Z-bottom-dims[2]) > tol:
                raise ValueError('Bottom/depth verification failed: ' + row['placement_id'])
            created.append(e.Id.ToString())
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise RuntimeError('Revit did not commit the footing transaction.')
    except:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            tx.RollBack()
        raise
    report['created_element_ids'] = created
    return report


OUT = run()
