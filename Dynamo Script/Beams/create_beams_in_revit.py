"""Dynamo CPython3. Create straight structural beams from schedule and endpoints."""
import csv
import json
import math
import os
import subprocess
import sys
import importlib.util
import clr
clr.AddReference('RevitAPI')
clr.AddReference('RevitServices')
clr.AddReference('System.Windows.Forms')
from Autodesk.Revit import DB
from Autodesk.Revit.DB.Structure import StructuralType
from RevitServices.Persistence import DocumentManager
from RevitServices.Transactions import TransactionManager
from System.Windows.Forms import OpenFileDialog, DialogResult


def pick_overload(method, *types):
    """Return one specific .NET overload. pythonnet 3 (newer Dynamo) uses .Overloads,
    pythonnet 2 (older Dynamo) uses .__overloads__. Returns None when neither works."""
    for attr in ('Overloads', '__overloads__'):
        holder = getattr(method, attr, None)
        if holder is None:
            continue
        try:
            return holder[types]
        except Exception:
            continue
    return None


def read_table(path, fields):
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if not set(fields).issubset(reader.fieldnames or []):
            raise ValueError('Missing headings in ' + path + ': ' + ', '.join(fields))
        return [r for r in reader if any(r.values())]


def num(s):
    v = float(s)
    if not math.isfinite(v):
        raise ValueError('Invalid number')
    return v


def type_name(s):
    return s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def length_param(s, name):
    ps = list(s.GetParameters(name))
    if len(ps) != 1 or ps[0].StorageType != DB.StorageType.Double:
        raise ValueError('Expected unique length type parameter ' + name)
    try:
        # the id text differs between Revit versions (for example ...length-2.0.0), so only look for "length"
        is_length = 'length' in str(ps[0].Definition.GetDataType().TypeId).lower()
    except Exception:
        is_length = True
    if not is_length:
        raise ValueError('Parameter is not a length: ' + name)
    return ps[0]


def run():
    path = IN[0] if IN and IN[0] else None
    if not path:
        dialog = OpenFileDialog()
        dialog.Filter = 'JSON settings (*.json)|*.json'
        try:
            if dialog.ShowDialog() != DialogResult.OK:
                return {'status':'Canceled'}
            path = dialog.FileName
        finally:
            dialog.Dispose()
    with open(str(path), encoding='utf-8-sig') as f:
        cfg = json.load(f)
    root = os.path.dirname(os.path.abspath(str(path)))
    mode = str(cfg.get('mode','preview')).strip().lower()
    coordinates = str(cfg.get('coordinate_system','')).strip().lower()
    if mode not in ('preview','create') or coordinates != 'revit_internal_mm':
        return {'status':'Incorrect beam Revit settings',
                'selected_file':os.path.abspath(str(path)),
                'mode_received':cfg.get('mode'),
                'coordinate_system_received':cfg.get('coordinate_system'),
                'action':'Select Universal Beam Toolkit/project_settings.json for Dynamo. cad_beam_settings.json is for the desktop CAD preparation script. Revit placement coordinates must be converted before using this graph.'}
    if cfg.get('auto_prepare'):
        drawing_name = str(cfg.get('dwg_name_contains','')).strip()
        environment = os.environ.copy()
        environment['CODEX_BEAM_DWG_NAME'] = drawing_name
        environment['CODEX_BEAM_EXPORT_PATH'] = os.path.join(root,cfg['cad_export'])
        if os.path.exists(environment['CODEX_BEAM_EXPORT_PATH']):
            os.remove(environment['CODEX_BEAM_EXPORT_PATH'])
        with open(os.path.join(root,'extract_open_cad.ps1'),encoding='utf-8-sig') as stream:
            command = stream.read() + '\n\n'
        powershell = os.path.join(os.environ.get('SystemRoot',r'C:\Windows'),
                                  'System32','WindowsPowerShell','v1.0','powershell.exe')
        result = subprocess.run([powershell,'-NoProfile','-Command','-'],input=command,
                                text=True,capture_output=True,env=environment,timeout=900)
        if result.returncode or not os.path.isfile(environment['CODEX_BEAM_EXPORT_PATH']):
            return {'status':'AutoCAD extraction failed','detail':result.stderr[-1500:] or result.stdout[-1500:]}
        with open(environment['CODEX_BEAM_EXPORT_PATH']+'.selected',encoding='utf-8-sig') as stream:
            selected_name = stream.read().strip()
        cfg['cad_name_contains'] = selected_name
        if not cfg.get('text_layers'):
            text_layers = set()
            with open(environment['CODEX_BEAM_EXPORT_PATH'],encoding='utf-8-sig') as stream:
                for raw in stream:
                    parts = raw.split('|',2)
                    if len(parts)==3 and parts[0]=='text':
                        text_layers.add(parts[1])
            cfg['text_layers']=list(text_layers)
        if not cfg.get('edge_layers'):
            layers = set()
            with open(environment['CODEX_BEAM_EXPORT_PATH'],encoding='utf-8-sig') as stream:
                for raw in stream:
                    parts = raw.split('|',2)
                    if len(parts)==3 and parts[0]=='line' and ('beam' in parts[1].lower() or 'fram' in parts[1].lower()):
                        layers.add(parts[1])
            if len(layers)!=1:
                return {'status':'Select one beam edge layer in edge_layers and cad_beam_edge_layer',
                        'candidate_layers':sorted(layers)}
            cfg['edge_layers']=list(layers)
            cfg['cad_beam_edge_layer']=next(iter(layers))
        helper = os.path.join(root,'prepare_beams.py')
        specification = importlib.util.spec_from_file_location('cad_beam_prepare',helper)
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        prepared = module.prepare(path,cfg)
        if not prepared['prepared']:
            return {'status':'No uniquely matched beam labels and edges','extraction':prepared}
        # Prepared endpoints are already converted to millimeters.
        cfg['cad_units_to_mm'] = 1
    key = cfg['project_key'].strip()
    if not key or '|' in key:
        raise ValueError('Set a stable project_key without |.')
    schedule = read_table(os.path.join(root,cfg['schedule_csv']), ['beam_type','family_name','seed_type','width_mm','depth_mm'])
    cad_source = cfg.get('placement_source') == 'cad_prepared'
    if cad_source:
        rows = read_table(os.path.join(root,cfg['placements_csv']), ['beam_id','beam_type','cad_start_x_mm','cad_start_y_mm','cad_end_x_mm','cad_end_y_mm','schedule_heading_m','verified_plan'])
    else:
        rows = read_table(os.path.join(root,cfg['placements_csv']), ['beam_id','beam_type','level_name','start_x_mm','start_y_mm','start_offset_mm','end_x_mm','end_y_mm','end_offset_mm','verified_plan'])
    doc = DocumentManager.Instance.CurrentDBDocument
    if doc is None or doc.IsFamilyDocument or doc.IsReadOnly:
        raise ValueError('Open an editable Revit project.')
    levels = {l.Name:l for l in DB.FilteredElementCollector(doc).OfClass(DB.Level)}
    if cad_source:
        level_map = cfg.get('level_by_heading',{})
        edge_layer = str(cfg.get('cad_beam_edge_layer','')).strip().lower()
        cad_units_to_mm = num(cfg.get('cad_units_to_mm',1))
        if not edge_layer or cad_units_to_mm <= 0:
            return {'status':'Set cad_beam_edge_layer and a positive cad_units_to_mm in project settings'}
        headings = sorted(set(r['schedule_heading_m'] for r in rows))
        if cfg.get('use_active_plan_level'):
            active_view = DocumentManager.Instance.CurrentUIApplication.ActiveUIDocument.ActiveView
            active_level = active_view.GenLevel if isinstance(active_view,DB.ViewPlan) else None
            if active_level is None:
                return {'status':'Open a Revit plan view at the target beam level'}
            level_map = {heading:active_level.Name for heading in headings}
        missing = [h for h in headings if level_map.get(h) not in levels]
        if missing:
            return {'status':'Assign existing Revit levels to the drawing headings',
                    'unmapped_headings':missing,'available_levels':sorted(levels)}
        links = list(DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance))
        def link_name(item):
            item_type = doc.GetElement(item.GetTypeId())
            if item_type is None:
                return ''
            try:
                return DB.Element.Name.GetValue(item_type) or ''
            except Exception:
                p = item_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                return (p.AsString() or '') if p else ''
        if cfg.get('cad_link_id'):
            links = [e for e in links if e.Id.ToString() == str(cfg['cad_link_id'])]
        else:
            links = [e for e in links if e.IsLinked]
            if cfg.get('cad_name_contains'):
                links = [e for e in links if cfg['cad_name_contains'].lower() in link_name(e).lower()]
        if len(links) != 1:
            return {'status':'Select one linked CAD instance in cad_link_id',
                    'available_cad_links':[{'id':e.Id.ToString(),'name':link_name(e)} for e in links]}
        link = links[0]
        method = cfg.get('cad_alignment_method')
        if method is None:
            geometry_lines = []
            def collect(geometry):
                for item in geometry:
                    if isinstance(item,DB.GeometryInstance):
                        collect(item.GetInstanceGeometry())
                    elif isinstance(item,DB.Line) or isinstance(item,DB.PolyLine):
                        style = doc.GetElement(item.GraphicsStyleId)
                        category = style.GraphicsStyleCategory if style else None
                        if category and category.Name.lower() == edge_layer:
                            if isinstance(item,DB.Line):
                                geometry_lines.append(item)
                            else:
                                pts = list(item.GetCoordinates())
                                for k in range(len(pts)-1):
                                    if pts[k].DistanceTo(pts[k+1]) > 1e-4:
                                        geometry_lines.append(DB.Line.CreateBound(pts[k],pts[k+1]))
            collect(link.get_Geometry(DB.Options()))
            scores = {}
            for label,transform in [('direct',DB.Transform.Identity),('link',link.GetTotalTransform())]:
                matched = 0
                for r in rows[:40]:
                    a = transform.OfPoint(DB.XYZ(num(r['cad_start_x_mm'])*cad_units_to_mm/304.8,num(r['cad_start_y_mm'])*cad_units_to_mm/304.8,0))
                    b = transform.OfPoint(DB.XYZ(num(r['cad_end_x_mm'])*cad_units_to_mm/304.8,num(r['cad_end_y_mm'])*cad_units_to_mm/304.8,0))
                    direction = b.Subtract(a).Normalize()
                    center = a.Add(b).Multiply(0.5)
                    half_width = float(next(t['width_mm'] for t in schedule if t['beam_type']==r['beam_type']))/609.6
                    count = 0
                    for edge in geometry_lines:
                        u,v = edge.GetEndPoint(0),edge.GetEndPoint(1)
                        edge_vector = v.Subtract(u)
                        if edge_vector.GetLength()<1: continue
                        edge_direction = edge_vector.Normalize()
                        if abs(abs(direction.DotProduct(edge_direction))-1)>0.005: continue
                        delta = center.Subtract(u)
                        across = abs(direction.X*delta.Y-direction.Y*delta.X)
                        along = delta.DotProduct(edge_direction)
                        if abs(across-half_width)<20/304.8 and -1<along<edge_vector.GetLength()+1:
                            count += 1
                            if count==2: break
                    if count==2: matched += 1
                scores[label]=matched
            winner=max(scores,key=scores.get)
            same_transform = link.GetTotalTransform().Origin.DistanceTo(DB.XYZ.Zero)<1e-6 and link.GetTotalTransform().BasisX.DistanceTo(DB.XYZ.BasisX)<1e-6 and link.GetTotalTransform().BasisY.DistanceTo(DB.XYZ.BasisY)<1e-6
            if same_transform and scores['direct']>=5:
                method='direct'
            elif scores[winner]>=5 and scores[winner]>scores['link' if winner=='direct' else 'direct']+3:
                method=winner
            else:
                return {'status':'CAD alignment could not be established automatically',
                        'linked_beam_edges':len(geometry_lines),'alignment_scores':scores,
                        'cad_link_id':link.Id.ToString()}
        if method not in ('direct','link'):
            preview = []
            for label,transform in [('direct',DB.Transform.Identity),('link',link.GetTotalTransform())]:
                r = rows[0]
                p = transform.OfPoint(DB.XYZ(num(r['cad_start_x_mm'])*cad_units_to_mm/304.8,num(r['cad_start_y_mm'])*cad_units_to_mm/304.8,0))
                preview.append({'method':label,'first_start_internal_mm':[p.X*304.8,p.Y*304.8]})
            return {'status':'Choose the CAD alignment method after checking a known beam in Revit',
                    'source_beams':len(rows),'cad_link_id':link.Id.ToString(),
                    'first_beam':rows[0]['beam_type'],'candidate_positions':preview}
        transform = DB.Transform.Identity if method == 'direct' else link.GetTotalTransform()
        active_view = DocumentManager.Instance.CurrentUIApplication.ActiveUIDocument.ActiveView
        crop = active_view.CropBox if isinstance(active_view,DB.ViewPlan) and active_view.CropBoxActive else None
        if cfg.get('require_active_crop',True) and crop is None:
            return {'status':'Enable Crop View on the target plan to isolate its CAD beams before creation'}
        visible_rows = []
        for r in rows:
            a = transform.OfPoint(DB.XYZ(num(r['cad_start_x_mm'])*cad_units_to_mm/304.8,num(r['cad_start_y_mm'])*cad_units_to_mm/304.8,0))
            b = transform.OfPoint(DB.XYZ(num(r['cad_end_x_mm'])*cad_units_to_mm/304.8,num(r['cad_end_y_mm'])*cad_units_to_mm/304.8,0))
            if crop is not None:
                midpoint = a.Add(b).Multiply(0.5)
                local = crop.Transform.Inverse.OfPoint(midpoint)
                if not (crop.Min.X <= local.X <= crop.Max.X and crop.Min.Y <= local.Y <= crop.Max.Y):
                    continue
            r['start_x_mm'],r['start_y_mm'] = str(a.X*304.8),str(a.Y*304.8)
            r['end_x_mm'],r['end_y_mm'] = str(b.X*304.8),str(b.Y*304.8)
            r['level_name'] = level_map[r['schedule_heading_m']]
            group_offset = str(cfg.get('offset_by_heading_mm',{}).get(r['schedule_heading_m'],0))
            r['start_offset_mm'] = r.get('start_offset_mm') or group_offset
            r['end_offset_mm'] = r.get('end_offset_mm') or group_offset
            visible_rows.append(r)
        rows = visible_rows
        if not rows:
            return {'status':'No prepared beam centers lie in the active plan crop','prepared_total':prepared.get('prepared') if cfg.get('auto_prepare') else None}
    symbols = list(DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(DB.BuiltInCategory.OST_StructuralFraming))
    types = {}
    for r in schedule:
        mark = r['beam_type'].strip()
        if not mark or mark in types:
            raise ValueError('Duplicate or empty beam type: ' + mark)
        matches = [s for s in symbols if s.FamilyName == r['family_name'] and type_name(s) == r['seed_type']]
        if len(matches) != 1:
            return {'status':'Load or select the matching beam family and seed type', 'beam_type':mark,
                    'loaded_types':sorted(set(s.FamilyName+' / '+type_name(s) for s in symbols))}
        dims = [num(r[k])/304.8 for k in ('width_mm','depth_mm')]
        if min(dims) <= 0:
            raise ValueError('Positive width and depth required: '+mark)
        captions = [cfg['parameters']['width'],cfg['parameters']['depth']]
        if captions[0] == captions[1]:
            raise ValueError('Width and depth parameters must be distinct.')
        for caption in captions:
            if length_param(matches[0],caption).IsReadOnly:
                raise ValueError('Read-only type parameter: '+caption)
        types[mark] = (matches[0],dims,captions)
    managed = {}
    for e in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_StructuralFraming).WhereElementIsNotElementType():
        p = e.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        tag = (p.AsString() or '').split('\n')[0] if p else ''
        if tag.startswith('BEAM|'+key+'|'):
            if tag in managed:
                raise ValueError('Duplicate managed beam identity: '+tag)
            managed[tag] = e
    pending, unchanged, conflicts, seen = [], [], [], set()
    tol = 1/304.8
    for r in rows:
        ident, mark = r['beam_id'].strip(), r['beam_type'].strip()
        if not ident or '|' in ident or ident in seen:
            raise ValueError('Invalid or duplicate beam_id: '+ident)
        seen.add(ident)
        if r['verified_plan'].strip().lower() != 'yes':
            conflicts.append({'beam_id':ident,'reason':'Plan location not verified'})
            continue
        if mark not in types or r['level_name'] not in levels:
            conflicts.append({'beam_id':ident,'reason':'Unknown type or level'})
            continue
        level = levels[r['level_name']]
        z = level.ProjectElevation
        a = DB.XYZ(num(r['start_x_mm'])/304.8,num(r['start_y_mm'])/304.8,z+num(r['start_offset_mm'])/304.8)
        b = DB.XYZ(num(r['end_x_mm'])/304.8,num(r['end_y_mm'])/304.8,z+num(r['end_offset_mm'])/304.8)
        if a.DistanceTo(b) <= max(tol, doc.Application.ShortCurveTolerance):
            conflicts.append({'beam_id':ident,'reason':'Beam too short'})
            continue
        tag = 'BEAM|'+key+'|'+ident
        if tag in managed:
            e = managed[tag]
            loc = e.Location
            curve = loc.Curve if isinstance(loc,DB.LocationCurve) else None
            seed,dims,captions = types[mark]
            correct = curve is not None and ((curve.GetEndPoint(0).DistanceTo(a)<tol and curve.GetEndPoint(1).DistanceTo(b)<tol) or (curve.GetEndPoint(0).DistanceTo(b)<tol and curve.GetEndPoint(1).DistanceTo(a)<tol))
            correct = correct and e.Symbol.Family.Id == seed.Family.Id and all(abs(length_param(e.Symbol,c).AsDouble()-v)<tol for c,v in zip(captions,dims))
            if correct:
                unchanged.append(ident)
            else:
                conflicts.append({'beam_id':ident,'reason':'Existing managed beam differs','element_id':e.Id.ToString()})
            continue
        pending.append((ident,mark,level,a,b,tag))
    report = {'mode':mode,'project':doc.Title,'new_count':len(pending),'unchanged':unchanged,'conflicts':conflicts,
              'proposed_ids':[r[0] for r in pending]}
    if mode == 'preview' or conflicts or not pending:
        return report
    TransactionManager.Instance.ForceCloseTransaction()
    tx = DB.Transaction(doc,'Create beams from schedule')
    tx.Start()
    try:
        resolved = {}
        create = pick_overload(doc.Create.NewFamilyInstance, DB.Curve, DB.FamilySymbol, DB.Level, StructuralType) or doc.Create.NewFamilyInstance
        ids = []
        for ident,mark,level,a,b,tag in pending:
            if mark not in resolved:
                seed,dims,captions = types[mark]
                tname = 'BS '+key+' '+mark
                same = [s for s in symbols if s.Family.Id == seed.Family.Id and type_name(s) == tname]
                symbol = same[0] if same else doc.GetElement(seed.Duplicate(tname).Id)
                if not same:
                    for c,v in zip(captions,dims):
                        length_param(symbol,c).Set(v)
                if any(abs(length_param(symbol,c).AsDouble()-v)>tol for c,v in zip(captions,dims)):
                    raise ValueError('Existing type dimension conflict: '+tname)
                if not symbol.IsActive:
                    symbol.Activate()
                    doc.Regenerate()
                resolved[mark] = symbol
            e = create(DB.Line.CreateBound(a,b),resolved[mark],level,StructuralType.Beam)
            e.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK).Set(ident)
            e.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set(tag)
            ids.append(e.Id.ToString())
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise RuntimeError('Revit did not commit the transaction.')
    except:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            tx.RollBack()
        raise
    report['created_ids'] = ids
    return report


OUT = run()
