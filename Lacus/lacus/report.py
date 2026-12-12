from dataclasses import asdict
from pathlib import Path
import html
import json
from .project import utc_now
from .contacts import list_contacts


def write_report(project,path,solution=None):
    path=Path(path)
    if path.exists():raise FileExistsError('Choose a new report filename.')
    esc=lambda value:html.escape(str(value))
    sources=project.swaths();rows=''.join(f'<tr><td>{s["id"]}</td><td>{esc(s["name"])}</td><td>{s["n"]:,}</td><td>{esc(json.loads(s["metadata"]).get("sha256",""))}</td></tr>' for s in sources)
    residuals=''
    if solution:
        residuals='<h2>Spatial holdout validation</h2><table><tr><th>Overlap</th><th>Before RMSE (m)</th><th>After RMSE (m)</th><th>After P95 |residual| (m)</th></tr>'
        for pair in solution['pairs']:
            a,b=pair['holdout']['before'],pair['holdout']['after']
            residuals+=f'<tr><td>{pair["i"]} ↔ {pair["j"]}</td><td>{a["rmse"]:.5f}</td><td>{b["rmse"]:.5f}</td><td>{b["p95_abs"]:.5f}</td></tr>'
        residuals+='</table><p>'+esc(' | '.join(solution['warnings']))+'</p>'
    with project.db() as db:history=[dict(r) for r in db.execute('SELECT * FROM history ORDER BY id')]
    content=f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>Lacus processing report</title>
    <style>body{{font:15px system-ui;color:#17324a;max-width:1100px;margin:45px auto;padding:20px;background:#f5f9fc}}h1{{color:#087d7c}}table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{border:1px solid #c9dae5;padding:9px;text-align:left;overflow-wrap:anywhere}}pre{{white-space:pre-wrap;background:#e6eff6;padding:15px}}.badge{{background:#d7f1eb;padding:12px;border-radius:8px}}</style>
    <h1>LACUS · Processing and interpretation report</h1><p>{esc(project.config.name)} · generated {esc(utc_now())}</p>
    <div class="badge">Relative object-space alignment. Absolute hydrographic accuracy is not established by overlap agreement.</div>
    <h2>Project reference</h2><pre>{esc(json.dumps(asdict(project.config),indent=2))}</pre>
    <h2>Source lineage</h2><p>Original bytes retained as immutable snapshots. Rejected observations remain flagged. Display levels do not set export resolution.</p>
    <table><tr><th>Line</th><th>Source</th><th>Observations</th><th>SHA-256</th></tr>{rows}</table>
    {residuals}<h2>Contacts</h2><pre>{esc(json.dumps(list_contacts(project),indent=2))}</pre>
    <h2>Adjustment parameters and safeguards</h2><pre>{esc(json.dumps(solution,indent=2))}</pre>
    <h2>Processing history</h2><pre>{esc(json.dumps(history,indent=2))}</pre>
    <h2>Validation boundaries</h2><p>Observation uncertainty is not inferred from overlap scatter. Empirical local-plane weights are not propagated sensor uncertainty. Synthetic results do not establish real-survey or lake-scale performance. OPALS execution and clean Windows installation require their respective environments.</p></html>'''
    path.write_text(content,encoding='utf-8');return str(path)
