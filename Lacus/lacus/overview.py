"""Offline georeferenced footprints for positioning checks."""
import numpy as np
import json
import hashlib
from scipy.spatial import ConvexHull,QhullError
from pyproj import Transformer
from .project import check_cancel,atomic_json


def swath_footprints(project,geographic=False,cancel=None):
    selected=project.swaths()
    identity=[(s['id'],s['n'],s['xmin'],s['ymin'],s['xmax'],s['ymax'],s['metadata']) for s in selected]
    key=hashlib.sha256(json.dumps([project.config.crs,project.config.qc_cell,geographic,identity],sort_keys=True).encode()).hexdigest()[:24]
    cache=project.root/'cache'/'footprints'/f'{key}.json'
    if cache.exists():
        try:
            result=json.loads(cache.read_text());
            for item in result:item['outline']=np.asarray(item['outline']);item['centre']=np.asarray(item['centre'])
            return result
        except (ValueError,OSError,KeyError):pass
    transform=Transformer.from_crs(project.config.crs,4326,always_xy=True) if geographic else None
    output=[]
    for source in selected:
        check_cancel(cancel);pieces=[]
        level=min(3,int(np.log2(project.config.tile_size/project.config.qc_cell)))
        for row in project.tile_rows(ids=[source['id']]):
            cells=project.cells(row,level)
            if len(cells):pieces.append(np.column_stack(project.cell_xy(row,cells,level)))
        points=np.concatenate(pieces) if pieces else np.empty((0,2))
        if len(points)>=3:
            try:outline=points[ConvexHull(points).vertices]
            except QhullError:outline=np.array([[source['xmin'],source['ymin']],[source['xmax'],source['ymin']],[source['xmax'],source['ymax']],[source['xmin'],source['ymax']]])
        else:outline=np.array([[source['xmin'],source['ymin']],[source['xmax'],source['ymin']],[source['xmax'],source['ymax']],[source['xmin'],source['ymax']]])
        centre=np.array([(source['xmin']+source['xmax'])/2,(source['ymin']+source['ymax'])/2])
        if transform:
            x,y=transform.transform(outline[:,0],outline[:,1],errcheck=True);outline=np.column_stack([x,y]);centre=np.array(transform.transform(*centre,errcheck=True))
        output.append(dict(id=source['id'],name=source['name'],outline=outline,centre=centre,
                           bounds=(source['xmin'],source['ymin'],source['xmax'],source['ymax']),kind='Approximate convex coverage footprint; not an exact shoreline'))
    cache.parent.mkdir(parents=True,exist_ok=True);atomic_json(cache,[dict(item,outline=item['outline'].tolist(),centre=item['centre'].tolist()) for item in output])
    return output
