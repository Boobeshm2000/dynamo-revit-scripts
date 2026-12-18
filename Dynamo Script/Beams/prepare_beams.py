"""Extract straight beam proposals from an AutoCAD BEAMEXPORT text file."""
import csv
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path


def write_csv(path, headings, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(headings)
        writer.writerows(rows)


def clean_text(value):
    """Remove MTEXT formatting such as \\A1; \\H2.5x; {..} and the %%c / %%d symbols."""
    value = re.sub(r'\\[A-Za-z][^;\\]*;', '', value)
    value = re.sub(r'\\[PpNn~]', ' ', value)
    value = value.replace('{', '').replace('}', '')
    return value


def prepare(settings_file, overrides=None):
    settings_file = Path(settings_file).resolve()
    folder = settings_file.parent
    settings = json.loads(settings_file.read_text(encoding='utf-8-sig'))
    if overrides:
        settings.update(overrides)
    unit = float(settings['cad_units_to_mm'])
    if unit <= 0:
        raise ValueError('cad_units_to_mm must be positive')
    text_layers = {x.lower() for x in settings.get('text_layers', [])}
    edge_layers = {x.lower() for x in settings.get('edge_layers', [])}
    texts, edges = [], []
    for raw in (folder / settings['cad_export']).read_text(encoding='utf-8-sig', errors='replace').splitlines():
        parts = raw.split('|')
        if parts[0] == 'text' and len(parts) >= 7 and (not text_layers or parts[1].lower() in text_layers):
            texts.append((parts[2], float(parts[3])*unit, float(parts[4])*unit,
                          float(parts[5]), clean_text('|'.join(parts[6:])).strip().upper()))
        elif parts[0] == 'line' and len(parts) == 7 and (parts[1].lower() in edge_layers if edge_layers
                                                           else ('beam' in parts[1].lower() or 'fram' in parts[1].lower())):
            edges.append((parts[2], *[float(x)*unit for x in parts[3:7]]))
    label_pattern = re.compile(settings.get('beam_label_pattern', r'^[A-Z]*B\d+[A-Z]*$'))
    size_pattern = re.compile(r'^\(?\s*(\d+(?:\.\d+)?)\s*[X×]\s*(\d+(?:\.\d+)?)\s*\)?$')
    labels = [(handle,x,y,angle,value) for handle,x,y,angle,value in texts if label_pattern.fullmatch(value)]
    sizes = [(x,y,angle,float(m.group(1)),float(m.group(2)))
             for _,x,y,angle,value in texts if (m := size_pattern.fullmatch(value))]
    paired = []
    minimum = float(settings.get('minimum_beam_length_mm',500))
    for i,(h,x,y,x2,y2) in enumerate(edges):
        span = math.hypot(x2-x,y2-y)
        if span < minimum:
            continue
        ux,uy = (x2-x)/span,(y2-y)/span
        for h2,a,b,c,d in edges[i+1:]:
            second = math.hypot(c-a,d-b)
            if second < minimum or abs(ux*(d-b)/second-uy*(c-a)/second) > 0.001:
                continue
            separation = (a-x)*(-uy)+(b-y)*ux
            if not 150 <= abs(separation) <= float(settings.get('maximum_beam_width_mm',2000)):
                continue
            t1,t2 = (a-x)*ux+(b-y)*uy,(c-x)*ux+(d-y)*uy
            lo,hi = max(0,min(t1,t2)),min(span,max(t1,t2))
            if hi-lo >= minimum:
                paired.append((h,h2,x-uy*separation/2,y+ux*separation/2,ux,uy,lo,hi,abs(separation)))
    rows, rejected = [], []
    search = float(settings.get('label_search_mm',1100))
    for handle,x,y,angle,mark in labels:
        near = sorted((math.hypot(x-sx,y-sy),width,depth) for sx,sy,rotation,width,depth in sizes
                      if abs(math.sin(rotation-angle)) < 0.025 and math.hypot(x-sx,y-sy) < search)
        if not near or (len(near)>1 and near[1][0]-near[0][0]<100 and near[1][1:]!=near[0][1:]):
            rejected.append((mark,handle,'Size missing or ambiguous'))
            continue
        _,width,depth=near[0]
        options=[]
        for edge1,edge2,cx,cy,ux,uy,lo,hi,measured in paired:
            if abs(measured-width)>float(settings.get('width_tolerance_mm',5)):
                continue
            if abs(math.cos(angle)*uy-math.sin(angle)*ux)>0.025:
                continue
            dx,dy=x-cx,y-cy
            along=dx*ux+dy*uy
            across=abs(-dx*uy+dy*ux)
            if lo-200<=along<=hi+200 and across<=max(850,width/2+400):
                start=(cx+lo*ux,cy+lo*uy)
                end=(cx+hi*ux,cy+hi*uy)
                options.append((across,edge1,edge2,*start,*end))
        options.sort()
        if not options or (len(options)>1 and options[1][0]-options[0][0]<100):
            rejected.append((mark,handle,'Beam edges missing or ambiguous'))
            continue
        _,edge1,edge2,x1,y1,x2,y2=options[0]
        rows.append((handle,mark,width,depth,edge1,edge2,x1,y1,x2,y2))
    reused=Counter(tuple(sorted((r[4],r[5]))) for r in rows)
    accepted=[]
    for row in rows:
        if reused[tuple(sorted((row[4],row[5])))]>1:
            rejected.append((row[1],row[0],'Edge pair assigned to several labels'))
        else:
            accepted.append(row)
    dimensions={}
    for _,mark,width,depth,*_ in accepted:
        dimensions.setdefault(mark,set()).add((width,depth))
    accepted=[r for r in accepted if len(dimensions[r[1]])==1]
    for row in rows:
        if len(dimensions.get(row[1],()))>1:
            rejected.append((row[1],row[0],'Beam mark has conflicting sizes'))
    family=settings['family_name']
    seed=settings['seed_type']
    write_csv(folder/'beam_schedule.csv',['beam_type','family_name','seed_type','width_mm','depth_mm'],
              [(mark,family,seed,*next(iter(values))) for mark,values in sorted(dimensions.items()) if len(values)==1])
    write_csv(folder/'beam_placements_cad.csv',
              ['beam_id','beam_type','cad_start_x_mm','cad_start_y_mm','cad_end_x_mm','cad_end_y_mm',
               'schedule_heading_m','verified_plan'],
              [(handle,mark,x1,y1,x2,y2,'ACTIVE_PLAN','yes') for handle,mark,_,_,_,_,x1,y1,x2,y2 in accepted])
    write_csv(folder/'beam_review.csv',['beam_mark','label_handle','reason'],rejected)
    return {'labels':len(labels),'prepared':len(accepted),'review':len(rejected)}


if __name__ == '__main__':
    print(json.dumps(prepare(sys.argv[1]),indent=2))
