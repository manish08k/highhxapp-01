"""Parse Jira and Linear issue exports into the existing transactional project importer."""
import csv
from datetime import date,datetime,timezone
from io import StringIO

def parse(source,name):
    if not isinstance(source,str) or not 1<=len(source)<=4000000 or "\0" in source:
        raise ValueError("Choose a UTF-8 issue export up to 4 MB.")
    reader=csv.reader(StringIO(source.lstrip("\ufeff"),newline=""),strict=True)
    try:
        columns=[c.strip().casefold() for c in next(reader)]
        jira="summary" in columns and "issue key" in columns
        if not jira and not ("title" in columns and ("id" in columns or "identifier" in columns)):
            raise ValueError("Expected Jira Summary and Issue key or Linear Title and ID.")
        if len(columns)>500:
            raise ValueError("Too many CSV columns.")
        tasks=[]
        lookup={}
        warnings=set()
        counts={}
        for values in reader:
            if not any(values):
                continue
            if len(tasks)>=1500 or len(values)!=len(columns):
                raise ValueError(f"Check column count and 1500 issue limit at CSV line {reader.line_num}.")
            fields=dict(zip(columns,values))
            def get(*keys):
                return next((fields[k].strip() for k in keys if fields.get(k,"").strip()),"")
            external=get("issue key") if jira else get("identifier","id")
            title=get("summary") if jira else get("title")
            if not external or not title or external in lookup:
                raise ValueError(f"Missing title or invalid identifier at CSV line {reader.line_num}.")
            key=len(tasks)+1
            for alias in (external,get("issue id") if jira else get("id")):
                if alias and lookup.setdefault(alias,key)!=key:
                    raise ValueError(f"Ambiguous identifier at CSV line {reader.line_num}.")
            state=get("status","state")
            status={"done":"done","closed":"done","resolved":"done","completed":"done",
                    "in progress":"doing","in review":"doing","started":"doing",
                    "open":"todo","todo":"todo","to do":"todo","unstarted":"todo","backlog":"backlog"}.get(state.casefold())
            if status is None:
                warnings.add("Unmapped states become backlog. Original values are in custom fields.")
                status="backlog"
            counts[status]=counts.get(status,0)+1
            rank=get("priority")
            priority={"highest":"urgent","blocker":"urgent","urgent":"urgent","high":"high",
                      "low":"low","lowest":"low","no priority":"none","none":"none"}.get(rank.casefold(),"normal")
            labels=[v.strip() for col,text in zip(columns,values) if col in ("label","labels")
                    for v in text.split(",") if v.strip()]
            extras={"Source ID":external,"Source status":state,"Source priority":rank}
            due=get("due date","due")
            if due:
                try:
                    due=date.fromisoformat(due).isoformat()
                except ValueError:
                    extras["Source due date"]=due
                    warnings.add("Non-ISO due dates retained as source fields.")
                    due=""
            estimate=get("estimate","story points","custom field (story points)","custom field (story point estimate)")
            points=0
            if estimate:
                try:
                    points=int(estimate.removesuffix(".0"))
                    if not 0<=points<=1000:
                        raise ValueError()
                except ValueError:
                    extras["Source estimate"]=estimate
                    points=0
                    warnings.add("Unsupported estimates retained as source fields.")
            task=dict(id=key,title=title,description=get("description"),status=status,priority=priority,
                      issue_type=get("issue type","type") or "Task",assignee=get("assignee"),labels=labels,
                      due=due,points=points,custom_fields=extras,parent=get("parent key","parent issue","parent"))
            for field,raw in (("created",get("created","created at")),("completed",get("resolved","completed","completed at"))):
                if not raw:
                    warnings.add("Missing timestamps use import time.") if field=="created" or status=="done" else None
                    continue
                try:
                    stamp=datetime.fromisoformat(raw.replace("Z","+00:00"))
                    if stamp.tzinfo is None:
                        raise ValueError()
                    task[field]=stamp.astimezone(timezone.utc).isoformat(timespec="seconds")
                except ValueError:
                    extras["Source "+field]=raw
                    warnings.add("Unsupported timestamps retained as source fields. Import time used.")
            tasks.append(task)
    except (csv.Error,StopIteration):
        raise ValueError("Malformed or empty issue CSV.") from None
    if not tasks:
        raise ValueError("No issues found.")
    for task in tasks:
        parent=task["parent"]
        task["parent"]=lookup.get(parent)
        if parent and not task["parent"]:
            task["custom_fields"]["Source parent"]=parent
            warnings.add("Missing parent references retained as source fields.")
    return {"name":name,"tasks":tasks},{"format":"Jira" if jira else "Linear","counts":counts,"warnings":sorted(warnings)}
