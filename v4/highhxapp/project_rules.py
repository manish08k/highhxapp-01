"""Declarative transition and assignment rules shared by all board clients."""
import json

STATES=("backlog","todo","doing","done")


def load(db,project):
    row=db.execute("SELECT revision,rules FROM project_rules WHERE project=?",(project,)).fetchone()
    return {"revision":row[0],"rules":json.loads(row[1])} if row else {"revision":0,"rules":{}}


def save(db,project,rules,revision):
    if type(revision) is not int or load(db,project)["revision"]!=revision:
        raise ValueError("Workflow changed. Reload the project.")
    validate(rules)
    db.execute("INSERT OR REPLACE INTO project_rules VALUES(?,?,?)",(project,revision+1,json.dumps(rules)))


def validate(rules):
    if not isinstance(rules,dict) or set(rules)-set(STATES):
        raise ValueError("Invalid workflow states.")
    for rule in rules.values():
        if not isinstance(rule,dict) or set(rule)-{"approval","sources","assignee","due","dependencies","limit","assign","label"}:
            raise ValueError("Unknown workflow setting.")
        sources=rule.get("sources",list(STATES))
        if not isinstance(sources,list) or len(sources)>4 or any(s not in STATES for s in sources):
            raise ValueError("Invalid source states.")
        for key in ("assignee","due","dependencies","approval"):
            if type(rule.get(key,False)) is not bool:
                raise ValueError("Invalid validation rule.")
        limit=rule.get("limit",0)
        if type(limit) is not int or not 0<=limit<=1500:
            raise ValueError("A column limit must be 0–1500.")
        for key,size in (("assign",100),("label",45)):
            value=rule.get(key,"")
            if not isinstance(value,str) or len(value)>size or not value.isprintable():
                raise ValueError("Invalid automatic assignment or label.")



def apply(db,project,previous,data):
    if not isinstance(data,dict):
        raise ValueError("Expected a task.")
    state=data.get("status","todo")
    if state not in STATES:
        raise ValueError("Invalid task status.")
    rule=load(db,project)["rules"].get(state,{})
    if not rule:
        return data
    entering=previous is None or previous["status"]!=state
    result=dict(data)
    if entering:
        if previous is not None and previous["status"] not in rule.get("sources",STATES):
            raise ValueError("This transition is disabled by the project workflow.")
        limit=rule.get("limit",0)
        if limit and db.execute("SELECT count(*) FROM tasks WHERE project=? AND status=?",
                                (project,state)).fetchone()[0]>=limit:
            raise ValueError("This column is at its task limit.")
        if rule.get("assign") and not result.get("assignee"):
            result["assignee"]=rule["assign"]
        if rule.get("label"):
            labels=result.get("labels",[])
            if not isinstance(labels,list):
                raise ValueError("Invalid labels.")
            if rule["label"] not in labels:
                result["labels"]=[*labels,rule["label"]]
    for key in ("assignee","due"):
        if rule.get(key) and not str(result.get(key,"")).strip():
            raise ValueError(f"Workflow requires {key} in {state}.")
    if rule.get("dependencies"):
        deps=result.get("dependencies",[])
        if not isinstance(deps,list) or len(deps)>100:
            raise ValueError("Invalid prerequisites.")
        for key in deps:
            if type(key) is not int or not 0<key<2**53 or not db.execute(
                    "SELECT 1 FROM tasks WHERE project=? AND id=? AND status='done'",(project,key)).fetchone():
                raise ValueError("Finish all prerequisites first.")
    return result
