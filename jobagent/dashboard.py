"""Builds output/dashboard.html - open it in any browser."""
import json

TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Job Agent</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#16181d;--mute:#667085;--line:#e4e7ec;--acc:#2b59c3;--good:#13804b;--mid:#b26b00;--bad:#b42318}
@media (prefers-color-scheme:dark){:root{--bg:#111316;--card:#1a1d22;--ink:#e8eaee;--mute:#98a2b3;--line:#2b3038;--acc:#7aa2ff;--good:#4cc38a;--mid:#f0a640;--bad:#f97066}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,Segoe UI,sans-serif}
header{padding:20px 16px 8px;max-width:1100px;margin:auto}h1{margin:0 0 4px;font-size:22px}.sub{color:var(--mute)}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-width:110px}
.stat b{display:block;font-size:20px}.stat span{color:var(--mute);font-size:12px}
.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;max-width:1100px;margin:auto;padding:0 16px 10px}
.tab{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:999px;padding:5px 12px;cursor:pointer}
.tab.on{background:var(--acc);border-color:var(--acc);color:#fff}input{flex:1;min-width:180px;padding:7px 10px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink)}
main{max-width:1100px;margin:auto;padding:0 16px 40px}.job{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:8px 0}
.top{display:flex;gap:12px;align-items:flex-start}.score{font-weight:700;font-size:18px;min-width:42px;text-align:center;border-radius:8px;padding:4px 0}
.s-good{color:var(--good)}.s-mid{color:var(--mid)}.s-bad{color:var(--bad)}.t{flex:1;min-width:0}.t a{color:var(--ink);font-weight:600;text-decoration:none}.t a:hover{color:var(--acc)}
.meta{color:var(--mute);font-size:12.5px;margin-top:2px}.pill{display:inline-block;font-size:11px;border:1px solid var(--line);border-radius:999px;padding:1px 8px;margin-left:6px;color:var(--mute)}
.why{margin-top:6px}.gaps{color:var(--mid);font-size:12.5px}details{margin-top:6px}summary{cursor:pointer;color:var(--acc)}
pre{white-space:pre-wrap;font:inherit;background:var(--bg);border-radius:8px;padding:10px;margin:6px 0}button.copy{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:6px;padding:3px 10px;cursor:pointer}
.empty{color:var(--mute);padding:30px;text-align:center}
.acts{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}.act{font-size:12.5px;border:1px solid var(--line);border-radius:6px;padding:3px 10px;color:var(--acc);text-decoration:none}
</style></head><body>
<header><h1>Job Agent</h1><div class="sub">Updated __UPDATED__ · run <code>python run.py apply</code> to go through the ready list</div>
<div class="stats" id="stats"></div></header>
<div class="bar" id="tabs"></div>
<main id="list"></main>
<script>
const JOBS = __DATA__;
const NAME = __NAME__;
const PITCH_SKILLS = __PITCH__;
const YEARS = __YEARS__;
const TABS = [["ready","Ready to apply"],["matched","Matched (no letter yet)"],["applied","Applied"],["interview","Interviews"],["later","Later"],["low","Low score"],["skipped","Skipped"],["filtered","Filtered out"],["all","All"]];
function li(q){return "https://www.linkedin.com/search/results/people/?keywords="+encodeURIComponent(q)}
function referral(j){return `Hi, I'm ${NAME}, a software engineer with about ${YEARS} years of experience in ${PITCH_SKILLS}. I'm applying for the ${j.title} role at ${j.company} and it looks like a strong fit. Would you be open to referring me, or pointing me to the right person? Happy to share my resume. Thank you!`}
let tab = "ready", q = "";
try { tab = localStorage.getItem("ja-tab") || tab } catch(e) {}
function el(t, c, txt){const e=document.createElement(t); if(c) e.className=c; if(txt!=null) e.textContent=txt; return e}
function render(){
  const st=document.getElementById("stats"); st.innerHTML="";
  const count=s=>JOBS.filter(j=>j.status===s).length;
  [["Found",JOBS.length],["Ready",count("ready")],["Applied",count("applied")],["Matched",count("matched")+count("ready")+count("applied")]].forEach(([k,v])=>{const d=el("div","stat");d.append(el("b",null,v),el("span",null,k));st.append(d)});
  const tb=document.getElementById("tabs"); tb.innerHTML="";
  TABS.forEach(([k,label])=>{const n=k==="all"?JOBS.length:count(k);const b=el("button","tab"+(k===tab?" on":""),`${label} (${n})`);b.onclick=()=>{tab=k;try{localStorage.setItem("ja-tab",k)}catch(e){};render()};tb.append(b)});
  const s=el("input");s.placeholder="Search title, company, city…";s.value=q;s.oninput=()=>{q=s.value;draw()};tb.append(s);
  draw();
}
function draw(){
  const L=document.getElementById("list"); L.innerHTML="";
  const ql=q.toLowerCase();
  const rows=JOBS.filter(j=>(tab==="all"||j.status===tab)&&(!ql||`${j.title} ${j.company} ${j.location}`.toLowerCase().includes(ql)))
     .sort((a,b)=>((b.priority??b.score)??-1)-((a.priority??a.score)??-1));
  if(!rows.length){L.append(el("div","empty","Nothing here yet."));return}
  rows.slice(0,400).forEach(j=>{
    const c=el("div","job"), top=el("div","top");
    const sc=j.score==null?"–":j.score; const cls=j.score>=75?"s-good":j.score>=60?"s-mid":"s-bad";
    top.append(el("div","score "+(j.score==null?"":cls),sc));
    const t=el("div","t"); const a=el("a",null,j.title); a.href=j.apply_url||j.url; a.target="_blank"; a.rel="noopener";
    t.append(a, el("span","pill",j.site), el("span","pill",j.status));
    if(j.priority!=null) t.append(el("span","pill","priority "+j.priority));
    t.append(el("div","meta",[j.company,j.location,j.salary||"salary not listed",j.posted&&("posted "+j.posted)].filter(Boolean).join(" · ")));
    if(j.score_reason) t.append(el("div","why",j.score_reason));
    if(j.missing) t.append(el("div","gaps","Gaps: "+j.missing));
    if(j.filter_reason && j.status==="filtered") t.append(el("div","meta","Filtered: "+j.filter_reason));
    if(j.cover_letter){const d=el("details");d.append(el("summary",null,"Cover letter & pitch"));
      const p=el("pre",null,j.cover_letter); const b=el("button","copy","Copy letter"); b.onclick=()=>navigator.clipboard.writeText(j.cover_letter).then(()=>b.textContent="Copied");
      d.append(p,b); if(j.pitch){d.append(el("pre",null,j.pitch))} t.append(d)}
    if(j.score!=null && j.score>=40){
      const acts=el("div","acts");
      const mk=(label,href)=>{const x=el("a","act",label);x.href=href;x.target="_blank";x.rel="noopener";acts.append(x)};
      if(j.emails){j.emails.split(",").map(s=>s.trim()).filter(Boolean).forEach(em=>mk("Email "+em,
        "mailto:"+em+"?subject="+encodeURIComponent("Application: "+j.title+" - "+NAME)+"&body="+encodeURIComponent((j.cover_letter||referral(j))+"\n\n(Resume attached)")))}
      mk("Find referrers", li(j.company+" software engineer"));
      mk("Find recruiter", li(j.company+" talent acquisition"));
      const rb=el("button","copy","Copy referral message"); rb.onclick=()=>navigator.clipboard.writeText(referral(j)).then(()=>rb.textContent="Copied");
      acts.append(rb); t.append(acts);
    }
    top.append(t); c.append(top); L.append(c);
  });
}
render();
</script></body></html>"""


def build(db, path, updated, profile=None):
    keep = ["id", "site", "title", "company", "location", "url", "apply_url", "salary", "posted",
            "status", "filter_reason", "score", "score_reason", "missing", "cover_letter", "pitch",
            "priority", "emails"]
    rows = []
    for j in db.all():
        r = {k: j.get(k) for k in keep}
        if r["status"] == "filtered":  # keep the file small: filtered jobs don't need text
            r["cover_letter"] = r["pitch"] = None
        rows.append(r)
    name = f"{(profile or {}).get('first_name', '')} {(profile or {}).get('last_name', '')}".strip()
    data = json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")
    path.parent.mkdir(parents=True, exist_ok=True)
    prof = profile or {}
    html = (TEMPLATE.replace("__DATA__", data).replace("__NAME__", json.dumps(name))
            .replace("__PITCH__", json.dumps(prof.get("pitch_skills", "software development")))
            .replace("__YEARS__", json.dumps(str(prof.get("years_experience", ""))))
            .replace("__UPDATED__", updated))
    path.write_text(html, encoding="utf-8")
    return path
