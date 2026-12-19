/* Project views render actual tasks and schedules from the local database. */
const PROJECT_STATUSES = { backlog: 'Backlog', todo: 'To do', doing: 'In progress', done: 'Done' };
const projectDate = (date = new Date()) => {
  const pad = value => String(value).padStart(2, '0');
  return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate());
};
const projectDay = value => new Date(value + 'T12:00:00');
const projectPlus = (date, days) => new Date(date.getFullYear(), date.getMonth(), date.getDate() + days, 12);
const projectNode = (type, text, css) => {
  const element = document.createElement(type);
  if (text !== null && text !== undefined) element.textContent = text;
  if (css) element.className = css;
  return element;
};
const projectButton = (text, handler, css = 'btn sm') => {
  const element = projectNode('button', text, css);
  element.type = 'button'; element.onclick = handler;
  return element;
};
const projectTimestamp = value => new Date(value).toLocaleString();

class ProjectViews {
  constructor(workspace) { this.work = workspace; }
  get state() { return this.work.project; }

  taskLink(task) {
    const button = projectButton(task.title, () => this.work.editor.task(task), 'project-task-link');
    button.title = task.title;
    return button;
  }

  card(task) {
    const article = projectNode('article', null, 'project-card');
    article.append(this.taskLink(task));
    const meta = [task.issue_type,task.assignee, task.due, task.priority !== 'none' && task.priority,
      task.points ? task.points + ' pts' : ''].filter(Boolean).join(' · ');
    if (meta) article.append(projectNode('small', meta));
    if (task.labels.length) {
      const row = projectNode('div', null, 'project-labels');
      task.labels.forEach(label => row.append(projectNode('span', label)));
      article.append(row);
    }
    if (task.due && task.due < projectDate() && task.status !== 'done') article.classList.add('overdue');
    return article;
  }

  board(tasks) {
    const board = projectNode('div', null, 'project-board');
    const states=Object.entries(PROJECT_STATUSES).flatMap(([status,title])=>[
      {status,title,lane:null},...(this.state.lanes||[]).filter(x=>x.state===status)
        .map(x=>({status,title:x.name+' · '+title,lane:x.name}))]);
    const same=(task,state)=>task.status===state.status&&(task.lane??null)===state.lane;
    const move=(task,state)=>this.work.mutate('save_task',{id:task.id,task:{...task,status:state.status,lane:state.lane}});
    board.style.gridTemplateColumns='repeat('+states.length+',minmax(240px,1fr))';
    board.style.overflowX='auto';
    for (const state of states) {
      const lane = projectNode('section', null, 'project-lane');
      const matches = tasks.filter(task => same(task,state));
      lane.append(projectNode('h3', state.title + ' · ' + matches.length),
        projectButton('New task', () => this.work.editor.task(null, { status:state.status,lane:state.lane,sprint:Number(this.work.sprint.value)||null })));
      lane.append(projectButton(state.lane?'Rename status':'Add status',()=>{
        const name=prompt('Custom status under '+PROJECT_STATUSES[state.status],state.lane||'');
        if(name!==null)this.work.mutate('save_lane',{state:state.status,previous:state.lane,name});
      }));
      if(state.lane)lane.append(projectButton('Remove status',()=>{
        if(confirm('Remove '+state.lane+'?'))this.work.mutate('remove_lane',{state:state.status,name:state.lane});
      }));
      for (const task of matches) {
        const card = this.card(task);
        const change=projectNode('select');change.setAttribute('aria-label','Move '+task.title);
        states.forEach((option,i)=>change.add(new Option(option.title,String(i),false,option===state)));
        change.onchange=async()=>{
          change.disabled=true;
          try{await move(task,states[change.selectedIndex]);}
          finally{change.selectedIndex=states.indexOf(state);change.disabled=false;}
        };
        card.append(change);
        card.draggable = true;
        card.ondragstart = event => event.dataTransfer.setData('text/highhx-task', String(task.id));
        lane.append(card);
      }
      lane.ondragover = event => { if (event.dataTransfer.types.includes('text/highhx-task')) event.preventDefault(); };
      lane.ondrop = event => {
        const id = Number(event.dataTransfer.getData('text/highhx-task'));
        const task = this.state.tasks.find(row => row.id === id);
        if (!task || same(task,state)) return;
        event.preventDefault();
        move(task,state);
      };
      board.append(lane);
    }
    return board;
  }

  list(tasks) {
    const root = projectNode('div', null, 'project-task-list');
    if (!tasks.length) root.append(projectNode('p', 'No matching tasks.'));
    const byId = new Map(this.state.tasks.map(task => [task.id, task.title]));
    for (const task of tasks) {
      const row = projectNode('div', null, 'project-task-row');
      row.append(this.taskLink(task), projectNode('span', task.lane||PROJECT_STATUSES[task.status]),
        projectNode('span', task.assignee || 'Unassigned'), projectNode('span', task.due || 'No due date'));
      if (task.parent) row.append(projectNode('small', 'Subtask of ' + (byId.get(task.parent) || 'a removed task')));
      root.append(row);
    }
    return root;
  }

  calendar(tasks) {
    const root = projectNode('div', null, 'project-calendar'), date = this.work.calendar;
    const nav = projectNode('header', null, 'knowledge-head');
    nav.append(projectButton('Previous month', () => this.shiftMonth(-1)),
      projectNode('h3', new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric' }).format(date)),
      projectButton('Next month', () => this.shiftMonth(1)));
    const month=projectNode('input');
    month.type='month';month.value=projectDate(date).slice(0,7);
    month.setAttribute('aria-label','Jump to month');
    month.onchange=()=>{
      if(!/^\d{4}-\d{2}$/.test(month.value))return;
      const target=projectDay(month.value+'-01');
      if(Number.isFinite(target.getTime())){this.work.calendar=target;this.work.render();}
    };
    nav.append(month,projectButton('Today',()=>{this.work.calendar=new Date();this.work.render();}));
    root.append(nav);
    const grid = projectNode('div', null, 'project-calendar-grid');
    for (const day of ['Mon','Tue','Wed','Thu','Fri','Sat','Sun']) grid.append(projectNode('b', day));
    const first = new Date(date.getFullYear(), date.getMonth(), 1, 12);
    const begin = projectPlus(first, -((first.getDay() + 6) % 7));
    const byDate = new Map();
    for (const task of tasks) {
      for (const key of new Set([task.start, task.due])) {
        if (!key) continue;
        if (!byDate.has(key)) byDate.set(key, []);
        byDate.get(key).push(task);
      }
    }
    for (let i = 0; i < 42; i++) {
      const day = projectPlus(begin, i), value = projectDate(day);
      const cell = projectNode('section', null, 'project-calendar-cell');
      if (day.getMonth() !== date.getMonth()) cell.classList.add('outside');
      const add = projectButton(String(day.getDate()), () => this.work.editor.task(null, { due: value }), 'project-calendar-day');
      add.setAttribute('aria-label', 'Add task due ' + value);
      cell.append(add);
      if(value===projectDate())add.setAttribute('aria-current','date');
      for(const task of byDate.get(value)||[]){
        const item=this.taskLink(task);
        item.textContent=(task.start===value&&task.due!==value?'Start · ':'Due · ')+task.title;
        item.draggable=true;
        item.ondragstart=e=>e.dataTransfer.setData('application/x-highhx-schedule',JSON.stringify([this.state.id,task.id,task.revision,value]));
        cell.append(item);
      }
      cell.ondragover=e=>{if(e.dataTransfer.types.includes('application/x-highhx-schedule'))e.preventDefault();};
      cell.ondrop=async e=>{
        const raw=e.dataTransfer.getData('application/x-highhx-schedule');
        if(!raw)return;
        e.preventDefault();
        try{
          const [project,id,revision,from]=JSON.parse(raw);
          const task=tasks.find(t=>t.id===id&&t.revision===revision);
          if(project!==this.state.id||!task||![task.start,task.due].includes(from)||!from||value===from)return;
          const delta=Math.round((Date.parse(value)-Date.parse(from))/86400000);
          const shift=d=>d?projectDate(projectPlus(projectDay(d),delta)):'';
          const start=shift(task.start),due=shift(task.due);
          if(await confirmBox('Move '+task.title+' to '+(start&&due?start+' through '+due:start||due)+'?', 'Move')&&project===this.state.id)
            await this.work.mutate('reschedule_tasks',{changes:[{id,revision,start,due}]},true);
        }catch(error){this.work.status.textContent=error.message;}
      };
      grid.append(cell);
    }
    root.append(grid);
    return root;
  }

  shiftMonth(delta) {
    const date = this.work.calendar;
    this.work.calendar = new Date(date.getFullYear(), date.getMonth() + delta, 1, 12);
    this.work.render();
  }

  timeline(tasks) {
    const root = projectNode('div', null, 'project-timeline'), dates = this.state.schedule;
    if (!tasks.length || !dates.days) { root.append(projectNode('p', 'No scheduled tasks.')); return root; }
    const header = projectNode('header', null, 'knowledge-head');
    header.append(projectNode('h3', 'Dependency schedule'),
      projectNode('span', dates.origin + ' · ' + dates.days + ' calendar days'));
    const changes=[],project=this.state.id;
    const critical=projectNode('input');critical.type='checkbox';
    const label=projectNode('label','Critical path only ');label.prepend(critical);
    critical.onchange=()=>{
      for(const row of root.querySelectorAll('[data-critical]'))row.hidden=critical.checked&&row.dataset.critical!=='true';
    };
    const apply=projectButton('Apply projected dates',async()=>{
      const batch=changes.filter(t=>!critical.checked||dates.tasks[t.id].critical);
      if(!batch.length){this.work.status.textContent='No pending date changes.';return;}
      if(await confirmBox('Replace start dates and deadlines for '+batch.length+' unfinished tasks with the displayed dependency schedule?', 'Reschedule')&&this.state.id===project)
        await this.work.mutate('reschedule_tasks',{changes:batch});
    });
    header.append(label,apply);
    root.append(header);
    const labels = new Map(this.state.tasks.map(task => [task.id, task.title]));
    for (const task of tasks) {
      const layout = dates.tasks[task.id];
      if (!layout) continue;
      const row = projectNode('div', null, 'project-time-row'), info = projectNode('div');
      info.append(this.taskLink(task));
      if (task.dependencies.length) info.append(projectNode('small',
        'After ' + task.dependencies.map(id => labels.get(id)).filter(Boolean).join(', ')));
      row.append(info);
      const track = projectNode('div', null, 'project-time-track');
      const active = projectNode('span', null, layout.critical ? 'critical' : '');
      active.style.left = (100 * layout.start / dates.days) + '%';
      active.style.width = (100 * (layout.end - layout.start) / dates.days) + '%';
      const from = projectDate(projectPlus(projectDay(dates.origin), layout.start));
      const through = projectDate(projectPlus(projectDay(dates.origin), layout.end - 1));
      row.dataset.critical=String(layout.critical);
      const schedule=projectNode('small',from+' → '+through+' · '+(layout.critical?'Critical path':layout.slack+'d slack'));
      info.append(schedule);
      if(task.due&&task.due<through)info.append(projectNode('strong',' Past deadline '+task.due));
      if(task.status!=='done'&&(task.start!==from||task.due!==through))
        changes.push({id:task.id,revision:task.revision,start:from,due:through});
      active.title = from + ' to ' + through + (layout.critical ? ' · critical path' : '');
      active.setAttribute('aria-label', active.title);
      active.tabIndex=0;active.setAttribute('role','button');
      active.onclick=()=>this.work.editor.task(task);
      active.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();active.click();}};
      track.append(active); row.append(track); root.append(row);
    }
    return root;
  }

  dependencies(tasks) {
    const root = projectNode('div', null, 'project-dependencies');
    const all = new Map(this.state.tasks.map(task => [task.id, task]));
    const rows = tasks.filter(task => task.dependencies.length);
    if (!rows.length) root.append(projectNode('p', 'No prerequisites have been added to these tasks.'));
    for (const task of rows) {
      const row = projectNode('div', null, 'project-task-row');
      task.dependencies.map(id => all.get(id)).filter(Boolean).forEach(dependency => row.append(this.taskLink(dependency)));
      row.append(projectNode('span', '→'), this.taskLink(task));
      root.append(row);
    }
    return root;
  }

  watches(){
    const root=projectNode('section'),state=this.state;
    const lookup=new Map(state.tasks.map(t=>[t.id,t]));
    root.append(projectNode('h3','Watching on this desktop'),projectButton('Refresh updates',()=>this.work.open(state.id,false).catch(e=>this.work.status.textContent=e.message)));
    if(!state.watches.length)root.append(projectNode('p','Choose Watch issue inside a saved issue to follow activity here.'));
    for(const watch of state.watches){
      const task=lookup.get(watch.task),row=projectNode('article',null,'project-card');
      row.append(this.taskLink(task),projectNode('p',watch.unread+' unread · '+(watch.latest||'No changes yet')));
      if(watch.unread)row.append(projectButton('Mark read',()=>this.work.mutate('watch_seen',{id:task.id,serial:watch.serial})));
      row.append(projectButton('Stop watching',()=>this.work.mutate('watch',{id:task.id,enabled:false})));
      root.append(row);
    }
    const names=new Set(),mentions=[];
    for(const task of state.tasks)for(const comment of task.comments){
      for(const match of comment.body.matchAll(/@\[([^\]\n]{1,100})\]/g)){
        names.add(match[1]);mentions.push({task,comment,name:match[1]});
      }
    }
    const picker=projectNode('select'),results=projectNode('section');
    picker.setAttribute('aria-label','Filter local mentions');
    picker.add(new Option('All mentions',''));
    for(const name of [...names].sort())picker.add(new Option(name,name));
    picker.onchange=()=>{
      results.replaceChildren();
      const seen=new Set();
      for(const {task,comment,name} of mentions){
        if((picker.value&&name!==picker.value)||seen.has(comment.id))continue;
        seen.add(comment.id);
        const line=projectNode('article');line.append(this.taskLink(task),projectNode('p',comment.body));results.append(line);
      }
      if(!seen.size)results.textContent='No mentions in project comments.';
    };
    root.append(projectNode('h3','Local comment mentions'),picker,results);picker.onchange();
    return root;
  }

  hierarchy(tasks){
    const root=projectNode('section'),list=projectNode('section');
    const all=this.state.tasks,lookup=new Map(all.map(t=>[t.id,t])),children=new Map();
    const kinds=['Initiative','Epic','Story','Task','Subtask','Bug','Feature request'];
    const types=new Set([...kinds,...all.map(t=>t.issue_type||'Task')]);
    const select=projectNode('select');select.setAttribute('aria-label','Issue type');
    select.add(new Option('All issue types',''));
    for(const type of types)select.add(new Option(type,type));
    for(const task of all){
      const id=task.parent||null;
      if(!children.has(id))children.set(id,[]);
      children.get(id).push(task);
    }
    const create=(type,parent=null)=>{
      const description=type==='Bug'?'Steps to reproduce\n\nExpected result\n\nActual result\n\nEnvironment\n':
        type==='Story'?'As a …\nI want …\nSo that …\n\nAcceptance criteria\n':
        type==='Feature request'?'Problem\n\nProposed outcome\n\nSuccess criteria\n':'';
      this.work.editor.task(null,{issue_type:type,description,parent});
    };
    const render=()=>{
      list.replaceChildren();
      const matching=new Set(tasks.filter(t=>!select.value||(t.issue_type||'Task')===select.value).map(t=>t.id));
      const visible=new Set();
      for(let id of matching){
        while(id&&!visible.has(id)){
          visible.add(id);id=lookup.get(id)?.parent;
        }
      }
      list.append(projectNode('p',matching.size+' matching issues · ancestors shown for context · totals include all descendants'));
      const stack=(children.get(null)||[]).map(task=>({task,depth:0})).reverse(),ordered=[];
      while(stack.length){
        const item=stack.pop();ordered.push(item);
        for(const child of [...(children.get(item.task.id)||[])].reverse())stack.push({task:child,depth:item.depth+1});
      }
      const rollups=new Map();
      for(let i=ordered.length-1;i>=0;i--){
        const t=ordered[i].task,stats={count:1,done:Number(t.status==='done'),points:t.points,delivered:t.status==='done'?t.points:0};
        for(const child of children.get(t.id)||[]){
          const values=rollups.get(child.id);
          for(const name in stats)stats[name]+=values[name];
        }
        rollups.set(t.id,stats);
      }
      const collapsed=new Set(),entries=[];
      const update=()=>{
        const hidden=new Set();
        for(const {task,row} of entries){
          row.hidden=hidden.has(task.parent)||collapsed.has(task.parent);
          if(row.hidden)hidden.add(task.id);
        }
      };
      for(const {task,depth} of ordered){
        if(!visible.has(task.id))continue;
        const row=projectNode('article',null,'project-card'),stats=rollups.get(task.id),kind=task.issue_type||'Task';
        row.style.marginInlineStart=Math.min(12,depth)*14+'px';
        entries.push({task,row});
        if(children.get(task.id)?.some(c=>visible.has(c.id))){
          const toggle=projectButton('Collapse',()=>{
            if(collapsed.has(task.id))collapsed.delete(task.id);else collapsed.add(task.id);
            toggle.textContent=collapsed.has(task.id)?'Expand':'Collapse';
            toggle.setAttribute('aria-expanded',String(!collapsed.has(task.id)));update();
          });
          toggle.setAttribute('aria-expanded','true');row.append(toggle);
        }
        row.append(projectNode('small',(matching.has(task.id)?'':'Context · ')+kind+' #'+task.id+' · '+PROJECT_STATUSES[task.status]+' '),this.taskLink(task));
        const bar=projectNode('progress');bar.max=stats.count;bar.value=stats.done;
        bar.setAttribute('aria-label',task.title+' completed issues including descendants');
        row.append(bar,projectNode('small',stats.done+'/'+stats.count+' complete · '+stats.delivered+'/'+stats.points+' points · '+(task.assignee||'Unassigned')));
        const child=kind==='Initiative'?'Epic':kind==='Epic'?'Story':'Subtask';
        row.append(projectButton('Add '+child,()=>create(child,task.id)));
        list.append(row);
      }
    };
    select.onchange=render;
    root.append(projectNode('h3','Issue hierarchy'),select,projectButton('New issue',()=>create(select.value||'Task')));
    const presets=projectNode('details');
    presets.append(projectNode('summary','Issue templates · '+this.state.issue_templates.length));
    if(!this.state.issue_templates.length)presets.append(projectNode('p','Open a saved issue and choose Save as issue template.'));
    for(const item of this.state.issue_templates){
      const line=projectNode('p',item.name+' · '+item.task.issue_type+' ');
      line.append(projectButton('Use template',()=>this.work.editor.task(null,item.task)),
        projectButton('Delete template',()=>{
          if(confirm('Delete template '+item.name+'?'))this.work.mutate('delete_issue_template',{name:item.name,version:item.revision});
        }));
      presets.append(line);
    }
    root.append(presets,list);render();return root;
  }

  sprintPlan(tasks){
    const root=projectNode('section'),sprints=this.state.sprints;
    const target=projectNode('select');target.setAttribute('aria-label','Move selected issues to');
    target.add(new Option('Unassigned backlog',''));
    for(const sprint of sprints)target.add(new Option(sprint.name,sprint.id));
    const summary=projectNode('output'),picked=new Map();
    const update=()=>{
      const sprint=sprints.find(s=>s.id===Number(target.value));
      const selected=[...picked.values()].reduce((n,t)=>n+t.points,0);
      const planned=sprint?this.state.tasks.filter(t=>t.sprint===sprint.id&&!picked.has(t.id)).reduce((n,t)=>n+t.points,selected):0;
      summary.textContent=picked.size+' selected · '+selected+' points'+(sprint?' · new load '+planned+
        (sprint.capacity?' / '+sprint.capacity+' pts'+(planned>sprint.capacity?' · over capacity':''):' points'):'');
      move.disabled=!picked.size||picked.size>100;
    };
    const move=projectButton('Move selected issues',()=>{
      const selected=Array.from(picked.values(),({id,revision})=>({id,revision}));
      if(!selected.length||selected.length>100)return;
      this.work.mutate('bulk_update',{changes:{sprint:Number(target.value)||null},selected});
    });
    target.onchange=update;
    root.append(projectNode('h3','Plan sprints'),projectNode('p','Choose up to 100 issues. Capacity includes issues outside the current filters. Moving changes sprint assignment only.'),
      target,move,summary,projectButton('New sprint',()=>this.work.editor.named('sprint')));
    for(const sprint of [{id:null,name:'Unassigned backlog'},...sprints]){
      const visible=tasks.filter(t=>(t.sprint||null)===sprint.id&&t.status!=='done');
      const block=projectNode('details');block.open=visible.length>0;
      block.append(projectNode('summary',sprint.name+' · '+visible.length+' open · '+visible.reduce((n,t)=>n+t.points,0)+' points'));
      if(sprint.id){
        block.append(projectNode('p',sprint.start+' – '+sprint.end+' · '+sprint.goal),
          projectButton('Edit sprint',()=>this.work.editor.named('sprint',sprint)),
          projectButton('Open Scrum board',()=>{
            this.work.sprint.value=String(sprint.id);this.work.view='board';this.work.render();
          }));
      }
      block.append(projectButton('Add issue',()=>this.work.editor.task(null,{sprint:sprint.id,status:sprint.id?'todo':'backlog'})));
      for(const task of visible){
        const row=projectNode('div',null,'project-task-row'),check=projectNode('input');check.type='checkbox';
        check.setAttribute('aria-label','Plan '+task.title);
        check.onchange=()=>{if(check.checked)picked.set(task.id,task);else picked.delete(task.id);update();};
        row.append(check,this.taskLink(task),projectNode('small',task.points+' pts · '+task.priority+' · '+(task.assignee||'Unassigned')));
        block.append(row);
      }
      root.append(block);
    }
    update();return root;
  }

  releases(tasks){
    const root=projectNode('section'),today=projectDate();
    const milestones=[...this.state.milestones].sort((a,b)=>(a.due||'9999').localeCompare(b.due||'9999'));
    root.append(projectNode('h3','Release roadmap'),projectNode('p','Milestones in due-date order. Counts follow active filters.'),
      projectButton('Add milestone',()=>this.work.editor.named('milestone')));
    for(const item of [...milestones,{id:null,name:'Unscheduled'}]){
      const rows=tasks.filter(task=>(task.milestone||null)===item.id);
      const done=rows.filter(t=>t.status==='done'),points=list=>list.reduce((n,t)=>n+t.points,0);
      const article=projectNode('article',null,'project-card');
      article.append(projectNode('h4',(item.due||'No target')+' · '+item.name));
      if(item.due&&item.due<today&&done.length<rows.length)article.append(projectNode('strong','Past target date'));
      if(item.id)article.append(projectButton('Edit target',()=>this.work.editor.named('milestone',item)));
      const bar=projectNode('progress');
      bar.max=rows.length||1;bar.value=done.length;bar.setAttribute('aria-label',item.name+' completed issues');
      article.append(bar,projectNode('p',done.length+' / '+rows.length+' issues · '+points(done)+' / '+points(rows)+' points delivered'));
      for(const t of rows){
        const row=projectNode('div');
        row.append(this.taskLink(t),projectNode('small',' · '+PROJECT_STATUSES[t.status]+(item.due&&t.due>item.due&&t.status!=='done'?' · due after release':'')));
        article.append(row);
      }
      root.append(article);
    }
    return root;
  }
  portfolio(){
    const root=projectNode('section'),list=projectNode('section'),summary=projectNode('output');
    const by=projectNode('select'),query=projectNode('input');
    by.setAttribute('aria-label','Portfolio order');query.setAttribute('aria-label','Find projects');
    query.type='search';query.placeholder='Filter projects';
    for(const key of ['name','overdue','remaining','unassigned','blocked'])by.add(new Option(key,key));
    const group=projectNode('select'),tools=projectNode('div');
    group.setAttribute('aria-label','Organization, workspace or department');
    let rows=[],nodes=new Map(),serial=0;
    const path=id=>{
      const chain=[];
      while(nodes.has(id)&&chain.length<3){
        const item=nodes.get(id);chain.unshift(item);id=item.parent;
      }
      return chain;
    };
    const label=id=>path(id).map(x=>x.name).join(' / ')||'Unassigned';
    const mutate=async(action,data)=>{
      try{await this.work.request('portfolio_'+action,data);await load();}
      catch(error){summary.textContent=error.message;this.work.status.textContent=error.message;}
    };
    const draw=()=>{
      const node=Number(group.value)||null,current=nodes.get(node);
      tools.replaceChildren();
      if(!current||current.kind!=='Department'){
        const kind=!current?'organization':current.kind==='Organization'?'workspace':'department';
        tools.append(projectButton('New '+kind,()=>{
          const name=prompt('Name for new '+kind);
          if(name!==null)return mutate('create',{node,name});
        }));
      }
      if(current){
        const expected=current.name;
        const panel=projectNode('details'),responsible=projectNode('input'),deadline=projectNode('input'),wip=projectNode('input');
        responsible.type=deadline.type='checkbox';
        responsible.checked=!!current.responsible;deadline.checked=!!current.deadline;
        wip.type='number';wip.min=0;wip.max=10000;wip.value=current.wip||0;
        panel.append(projectNode('summary','In-progress work policy'),
          projectNode('p','Applies to every project below this group. Parent rules also apply. Existing work must comply.'));
        for(const [field,title] of [[responsible,'Require assignee'],[deadline,'Require due date'],[wip,'Maximum per project (0 for unlimited)']]){
          const caption=projectNode('label',title);caption.append(field);panel.append(caption);
        }
        panel.append(projectButton('Apply policy',()=>mutate('policy',{node,version:current.version,
          responsible:responsible.checked,deadline:deadline.checked,wip:wip.valueAsNumber})));
        tools.append(panel);
        tools.append(projectButton('Rename '+current.kind,()=>{
          const name=prompt('Rename '+current.kind,expected);
          if(name!==null)return mutate('rename',{node,expected,name});
        }),projectButton('Remove empty group',()=>{
          if(confirm('Remove '+label(node)+'?'))return mutate('remove',{node,expected});
        }));
      }
      const visible=rows.filter(r=>(!node||path(r.node).some(x=>x.id===node))&&r.name.toLowerCase().includes(query.value.trim().toLowerCase()))
        .sort((a,b)=>by.value==='name'?a.name.localeCompare(b.name):b[by.value]-a[by.value]);
      const sum=k=>visible.reduce((n,r)=>n+r[k],0);
      summary.textContent=visible.length+' projects · '+sum('remaining')+' open points · '+sum('overdue')+' overdue issues';
      list.replaceChildren();
      for(const row of visible){
        const article=projectNode('article',null,'project-card');
        article.append(projectButton(row.name,async()=>{
          if(this.work.busy)return;
          try{this.work.view='dashboard';await this.work.open(row.id);store.set('projectView','dashboard');}
          catch(error){this.work.view='portfolio';this.work.status.textContent=error.message;}
        }));
        const meter=projectNode('progress');meter.max=row.total||1;meter.value=row.finished;
        meter.setAttribute('aria-label',row.name+' tasks completed');
        article.append(meter,projectNode('p',row.finished+' / '+row.total+' completed · '+row.remaining+' open points'),
          projectNode('p',row.blocked+' blocked · '+row.unassigned+' unassigned · '+row.overdue+' overdue'));
        if(row.next_due)article.append(projectNode('small','Earliest open deadline '+row.next_due));
        const sla=row.sla||{},panel=projectNode('details');
        const target=projectNode('input'),warning=projectNode('input'),urgent=projectNode('input');
        target.type=warning.type='number';target.min=warning.min=0;target.max=87600;warning.max=87599;
        target.value=sla.hours||0;warning.value=sla.warning||0;urgent.type='checkbox';urgent.checked=!!sla.escalate;
        panel.append(projectNode('summary',sla.hours?
          'SLA · '+sla.hours+'h · '+sla.breached+' breached · '+sla.warningCount+' approaching':'Set resolution SLA'));
        if(sla.hours)panel.append(projectNode('p',sla.open+' open · '+sla.onTime+' resolved on time · '+sla.late+' resolved late'+
          (sla.next?' · Next deadline '+projectTimestamp(sla.next*1000):'')));
        panel.append(projectNode('p','Elapsed hours since creation, including weekends. Changes apply to existing issues and recalculate history. Desktop alerts and escalation run while the app is open.'));
        for(const [input,text] of [[target,'Resolution hours (0 disables)'],[warning,'Warn hours before deadline'],[urgent,'Raise breached issues to urgent once per policy version']]){
          const label=projectNode('label',text);label.append(input);panel.append(label,projectNode('br'));
        }
        const feedback=projectNode('output');
        panel.append(projectButton('Save resolution rules',async event=>{
          const button=event.currentTarget;
          if(urgent.checked&&!confirm('Escalate all existing and future overdue issues in this project to urgent?'))return;
          button.disabled=true;
          try{
            await this.work.request('resolution_target',{project:row.id,hours:target.valueAsNumber,
              warning:warning.valueAsNumber,escalate:urgent.checked,version:sla.version});
            feedback.textContent='Saved';await load();
          }catch(error){feedback.textContent=error.message;}
          finally{button.disabled=false;}
        }),feedback);
        article.append(panel);
        const links=projectNode('details');
        const pending=row.requires.map(id=>rows.find(r=>r.id===id)).filter(r=>r&&r.finished<r.total);
        article.append(projectNode('p',label(row.node)));
        if(pending.length)article.append(projectNode('strong','Waiting for '+pending.map(r=>r.name).join(', ')));
        links.append(projectNode('summary','Placement and prerequisites ('+row.requires.length+')'));
        links.ontoggle=()=>{
          if(!links.open||links.childElementCount>1)return;
          const target=projectNode('select'),choices=projectNode('fieldset');
          target.setAttribute('aria-label','Project location');
          target.add(new Option('Unassigned',''));
          for(const n of nodes.values())if(n.kind!=='Organization')target.add(new Option(label(n.id),n.id));
          target.value=row.node||'';
          if(row.node&&!target.value){links.append(projectNode('p','Location changed. Refresh portfolio.'));return;}
          choices.append(projectNode('legend','Release prerequisites · advisory'));
          for(const item of rows)if(item.id!==row.id){
            const input=projectNode('input'),caption=projectNode('label');
            input.type='checkbox';input.value=item.id;input.checked=row.requires.includes(item.id);
            caption.append(input,' #'+item.id+' '+item.name+' · '+item.finished+'/'+item.total+' done');
            choices.append(caption,projectNode('br'));
          }
          links.append(target,choices,projectButton('Save placement and links',()=>mutate('assign',{
            project:row.id,node:Number(target.value)||null,revision:row.revision,
            requires:Array.from(choices.querySelectorAll(':checked'),el=>Number(el.value))
          })));
        };
        article.append(links);
        list.append(article);
      }
    };
    const load=async()=>{
      const ticket=++serial;
      try{
        const [projects,directory]=await Promise.all(['portfolio','portfolio_directory'].map(action=>this.work.request(action)));
        if(ticket!==serial)return;
        const previous=group.value;
        rows=projects;nodes=new Map(directory.map(n=>[n.id,n]));
        group.replaceChildren(new Option('All organizations',''));
        for(const n of directory)group.add(new Option(n.kind+' · '+label(n.id),n.id));
        if(nodes.has(Number(previous)))group.value=previous;
        draw();
      }
      catch(error){summary.textContent=error.message;}
    };
    group.onchange=query.oninput=by.onchange=draw;
    root.append(projectNode('h3','Local project portfolio'),group,tools,query,by,projectButton('Refresh portfolio',load),summary,list);
    load();return root;
  }
  flowReport(tasks){
    const root=projectNode('section'),project=this.state.id;
    const output=projectNode('section');output.setAttribute('aria-live','polite');
    const all=new Map(this.state.tasks.map(t=>[t.id,t]));
    const open=tasks.filter(t=>t.status!=='done');
    const risks=[
      ['Overdue',open.filter(t=>t.due&&t.due<projectDate())],
      ['Blocked by prerequisites',open.filter(t=>t.dependencies.some(id=>all.get(id)?.status!=='done'))],
      ['Unassigned',open.filter(t=>!t.assignee)],
      ['No due date',open.filter(t=>!t.due)],
      ['Over estimate',tasks.filter(t=>t.estimate_minutes&&t.worklogs.reduce((n,w)=>n+w.minutes,0)>t.estimate_minutes)]
    ];
    root.append(projectNode('h3','Delivery risks'));
    for(const [name,rows] of risks){
      const box=projectNode('details');box.append(projectNode('summary',name+' · '+rows.length));
      for(const t of rows)box.append(this.taskLink(t));
      root.append(box);
    }
    const load=projectButton('Show cycle times and cumulative flow',async()=>{
      load.disabled=true;output.replaceChildren();
      try{
        const events=await api('/api/projects',{action:'flow',project});
        const days=new Map(),starts=new Map(),cycles=[],selected=new Set(tasks.map(t=>t.id));
        const counts={backlog:0,todo:0,doing:0,done:0},states=new Map();
        for(const e of events){
          if(!selected.has(e.task))continue;
          const before=states.get(e.task);
          if(before)counts[before]--;
          counts[e.status]++;states.set(e.task,e.status);
          days.set(e.at.slice(0,10),{...counts});
          if(before==='done')starts.delete(e.task);
          if(e.status==='doing'&&!starts.has(e.task))starts.set(e.task,Date.parse(e.at));
          if(e.status==='done'&&starts.has(e.task)){
            const hours=(Date.parse(e.at)-starts.get(e.task))/3600000;
            if(hours>=0)cycles.push({id:e.task,end:e.at,hours});
          }
        }
        output.append(projectNode('p','UTC dates with changes · current filtered tasks since tracking began. Cycle time spans first observed entry into In progress through completion. Reopening starts a new cycle.'));
        if(cycles.length){
          const detail=projectNode('details');
          detail.append(projectNode('summary',cycles.length+' completed cycles · mean '+(cycles.reduce((n,c)=>n+c.hours,0)/cycles.length).toFixed(2)+' hours'));
          for(const c of cycles.reverse()){
            const row=projectNode('div',c.end.slice(0,10)+' · '+c.hours.toFixed(2)+' h · ');
            row.append(this.taskLink(all.get(c.id)));detail.append(row);
          }
          output.append(detail);
        }else output.append(projectNode('p','No complete cycles recorded.'));
        const table=projectNode('table'),header=projectNode('tr');
        for(const label of ['UTC day','Done','In progress','To do','Backlog','Distribution'])header.append(projectNode('th',label));
        table.append(header);
        const colors=['#25855a','#3878d8','#c9912c','#85879b'];
        for(const [date,values] of days){
          const row=projectNode('tr'),bar=projectNode('td');bar.style.width='36%';
          row.append(projectNode('td',date));
          ['done','doing','todo','backlog'].forEach((key,i)=>{
            row.append(projectNode('td',values[key]));
            const segment=projectNode('span');
            segment.style.cssText='display:inline-block;height:1em;background:'+colors[i]+';width:'+values[key]*100/tasks.length+'%';
            segment.title=PROJECT_STATUSES[key]+' '+values[key];bar.append(segment);
          });
          row.append(bar);table.append(row);
        }
        if(days.size)output.append(table);
      }catch(error){output.textContent=error.message;}finally{load.disabled=false;}
    });
    root.append(load,output);return root;
  }
  effort(tasks){
    const section=projectNode('section'),table=projectNode('table');
    const row=(data,tag='td')=>{
      const tr=projectNode('tr');
      for(const item of data)tr.append(projectNode(tag,String(item)));
      table.append(tr);
    };
    row(['Issue','Assigned to','Open points','Estimated min','Logged min','Variance min','Lead days'],'th');
    const durations=[],entries=[];
    for(const task of tasks){
      const logs=task.worklogs||[],minutes=logs.reduce((n,l)=>n+l.minutes,0);
      const estimate=task.estimate_minutes||0;
      const days=task.completed?(Date.parse(task.completed)-Date.parse(task.created))/86400000:null;
      if(Number.isFinite(days)&&days>=0)durations.push(days);
      row(['#'+task.id+' '+task.title,task.assignee||'Unassigned',task.status==='done'?0:task.points,
        estimate||'—',minutes,estimate?minutes-estimate:'—',Number.isFinite(days)?days.toFixed(2):'—']);
      for(const log of logs)entries.push([log.created,task.id,task.title,log.minutes,log.note]);
    }
    durations.sort((a,b)=>a-b);
    const percentile=p=>durations[Math.ceil(p*durations.length)-1].toFixed(2);
    section.append(projectNode('h3','Issue effort and lead time'));
    if(durations.length)section.append(projectNode('p','Lead days from creation to completion · median '+percentile(.5)+' · 90th percentile '+percentile(.9)));
    section.append(table);
    const details=projectNode('details');
    details.append(projectNode('summary',entries.length+' time entries'));
    entries.sort((a,b)=>Date.parse(b[0])-Date.parse(a[0]));
    for(const [time,id,title,minutes,note] of entries){
      details.append(projectNode('p',new Date(time).toLocaleString()+' · #'+id+' '+title+' · '+minutes+' min · '+(note||'')));
    }
    section.append(details);
    return section;
  }

  printReport(section){
    const frame=document.createElement('iframe');
    frame.title='Filtered project report';
    frame.style.cssText='position:fixed;width:1px;height:1px;left:-100px;border:none';
    document.body.append(frame);
    try{
      const doc=frame.contentDocument,style=doc.createElement('style');
      style.textContent='body{font:11pt system-ui}table{border-collapse:collapse;width:100%}td,th{padding:5px;border:1px solid #999;text-align:left;overflow-wrap:anywhere}tr{break-inside:avoid}';
      doc.head.append(style);
      doc.title='Project report '+projectDate();
      const copy=section.cloneNode(true);
      copy.querySelectorAll('details').forEach(d=>d.open=true);
      doc.body.append(projectNode('h1',(this.state.name||'Project')+' · '+projectDate()),copy);
      frame.contentWindow.onafterprint=()=>frame.remove();
      frame.contentWindow.print();
      setTimeout(()=>frame.remove(),120000);
    }catch(error){
      frame.remove();this.work.status.textContent='Cannot print here. Open the workspace in a browser with printing enabled.';
    }
  }
  reports(tasks){
    const root=projectNode('section'),people=new Map(),dates=new Map();
    let days=0,done=0,total=0;
    for(const task of tasks){
      const person=task.assignee||'Unassigned';
      const group=people.get(person)||{open:0,points:0,done:0};
      total+=task.points;
      if(task.status==='done'&&task.completed){
        const end=new Date(task.completed),date=end.toISOString().slice(0,10);
        days+=(end-new Date(task.created))/86400000;done++;group.done++;
        dates.set(date,(dates.get(date)||0)+task.points);
      }else{group.open++;group.points+=task.points;}
      people.set(person,group);
    }
    root.append(projectNode('h3','Filtered workload · '+tasks.length+' tasks'),
      projectNode('p',done?done+' completed · mean lead time '+(days/done).toFixed(2)+' days':'No completed tasks in this selection'));
    const estimated=tasks.reduce((n,t)=>n+(t.estimate_minutes||0),0);
    const actual=tasks.reduce((n,t)=>n+(t.worklogs||[]).reduce((a,l)=>a+l.minutes,0),0);
    root.append(projectNode('p',estimated+' estimated minutes · '+actual+' logged · variance '+(actual-estimated)+' minutes'));
    for(const [name,g] of people)root.append(projectNode('p',name+' · '+g.open+' open · '+g.points+' open points · '+g.done+' completed'));
    if(dates.size&&total){
      root.append(projectNode('h3','Completion by day · UTC'),projectNode('p','Cumulative points against the current selection. Historical scope changes are excluded.'));
      let cumulative=0;
      for(const date of [...dates.keys()].sort()){
        cumulative+=dates.get(date);
        const row=projectNode('p',date+' · '+cumulative+' done · '+(total-cumulative)+' remaining ');
        for(const [title,value] of [['Completed',cumulative],['Remaining',total-cumulative]]){
          const bar=projectNode('progress');bar.max=total;bar.value=value;
          bar.setAttribute('aria-label',date+' '+title);row.append(bar);
        }
        root.append(row);
      }
    }
    root.append(this.effort(tasks));
    const printable=projectNode('section');
    printable.append(...Array.from(root.children));
    root.append(projectButton('Print filtered report / Save PDF',()=>this.printReport(printable)),printable);
    const csv=projectButton('Export filtered CSV',()=>{
      const columns=['id','issue_type','estimate_minutes','actual_minutes','collaborators','title','description','status','priority','assignee','labels','points','start','due','created','completed'];
      const cell=value=>{
        let text=String(value??'');
        if(/^\s*[=+@-]|^[\t\r\n]/.test(text))text="'"+text;
        return '"'+text.replaceAll('"','""')+'"';
      };
      const rows=[columns,...tasks.map(task=>columns.map(k=>k==='actual_minutes'?(task.worklogs||[]).reduce((n,l)=>n+l.minutes,0):task[k]))];
      downloadCanvasFile(new Blob([rows.map(row=>row.map(cell).join(',')).join('\r\n')],{type:'text/csv'}),'tasks.csv');
    });
    root.append(this.flowReport(tasks),csv,projectNode('h3','Bulk edit · up to 100 tasks'));
    const selected=new Map(),checks=[],field=projectNode('select'),value=projectNode('input');
    field.setAttribute('aria-label','Change field');value.setAttribute('aria-label','New value');
    const choice=projectNode('select');choice.setAttribute('aria-label','Assignment');
    for(const key of ['assignee','priority','status','due','issue_type','add_label','remove_label','add_collaborator','remove_collaborator','points','estimate_minutes','milestone','sprint'])
      field.add(new Option(key.replaceAll('_',' '),key));
    field.onchange=()=>{
      const assignment=['milestone','sprint'].includes(field.value);
      value.hidden=assignment;choice.hidden=!assignment;
      choice.replaceChildren(new Option('Unassigned',''));
      if(assignment)for(const item of this.state[field.value+'s'])choice.add(new Option(item.name,item.id));
      value.value='';value.type=field.value==='due'?'date':['points','estimate_minutes'].includes(field.value)?'number':'text';
      value.placeholder=field.value==='status'?'backlog, todo, doing, done':field.value==='priority'?'none, low, normal, high, urgent':'New value';
    };
    field.onchange();
    const apply=projectButton('Apply to selection',async()=>{
      if(!selected.size||selected.size>100){this.work.status.textContent='Select 1–100 tasks';return;}
      if(!confirm('Update '+selected.size+' tasks?'))return;
      const next=value.hidden?(Number(choice.value)||null):value.type==='number'?value.valueAsNumber:value.value;
      if(typeof next==='number'&&!Number.isSafeInteger(next)){this.work.status.textContent='Enter a whole number.';return;}
      await this.work.mutate('bulk_update',{selected:[...selected.values()],changes:{[field.value]:next}});
    });
    root.append(field,value,choice,apply,projectButton('Toggle first 100',()=>{
      const next=!checks.slice(0,100).every(c=>c.checked);
      checks.forEach((c,i)=>{c.checked=next&&i<100;c.onchange();});
    }));
    for(const {id,title,revision} of tasks){
      const label=projectNode('label'),check=projectNode('input');check.type='checkbox';
      check.onchange=()=>check.checked?selected.set(id,{id,revision}):selected.delete(id);
      checks.push(check);label.append(check,' #'+id+' '+title);root.append(projectNode('br'),label);
    }
    return root;
  }

  deployments(){
    const project=this.state.id, root=projectNode('details'), list=projectNode('section'), tools=projectNode('div');
    const status=projectNode('output'), key=projectNode('input'), form=projectNode('div'), fields={};
    key.hidden=true;key.readOnly=true;key.type='password';key.autocomplete='off';
    key.setAttribute('aria-label','Deployment token, select and copy now');
    const request=(action,data={})=>this.work.request(action,{...data,project});
    let generation=0;
    const load=async before=>{
      const ticket=++generation;
      try{
        const response=await request('deployments',{before});
        if(ticket!==generation||!root.open)return;
        const change=async enabled=>{
          if(!confirm('Invalidate the previous deployment token for this project?'))return;
          try{
            const issued=await request('deployment_key',{revision:response.revision,enabled});
            if(!root.open||!root.isConnected)return;
            key.value=issued.token||'';key.hidden=!enabled;
            status.textContent=enabled?'Copy the selected token now. Closing this panel clears it.':'Access revoked.';
            if(enabled){key.focus();key.select();}
            await load();
          }catch(error){status.textContent=error.message;}
        };
        tools.replaceChildren(projectButton(response.enabled?'Rotate webhook token':'Enable deployment webhook',()=>change(true)));
        if(response.enabled)tools.append(projectButton('Revoke token',()=>change(false)));
        list.replaceChildren();
        if(!response.events.length)list.append(projectNode('p','No deployment events recorded.'));
        for(const item of response.events){
          const line=projectNode('p',projectTimestamp(item.received)+' · '+item.environment+' · '+item.release+' · '+item.result+' · '+item.event);
          if(item.link){
            const a=projectNode('a',' View source');a.href=item.link;a.target='_blank';a.rel='noopener noreferrer';line.append(a);
          }
          list.append(line);
        }
        if(response.more)list.append(projectButton('Older events',()=>load(response.events.at(-1).id)));
      }catch(error){status.textContent=error.message;}
    };
    for(const name of ['event','environment','release','result','link']){
      const label=projectNode('label',name==='link'?'Forge link (optional)':name==='event'?'Unique event ID':name);
      const input=fields[name]=projectNode(name==='result'?'select':'input');
      if(name==='result')for(const value of ['started','succeeded','failed','rolled-back','cancelled'])input.add(new Option(value,value));
      else input.maxLength=name==='link'?600:120;
      label.append(input);form.append(label);
    }
    form.append(projectButton('Record deployment event',async e=>{
      const button=e.currentTarget;button.disabled=true;
      try{
        const result=await request('deployment_record',Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,v.value.trim()])));
        status.textContent=result.duplicate?'Already recorded.':'Recorded.';
        fields.event.value='';await load();
      }catch(error){status.textContent=error.message;}
      finally{button.disabled=false;}
    }));
    root.append(projectNode('summary','Deployment history and webhook'),form,
      projectNode('p','For CI, POST JSON to /hooks/deployment on your HTTPS collaboration server with a Bearer token. Fields: event, environment, release, result, optional link. Use a new event ID for each state change.'),
      tools,status,key,projectButton('Latest events',()=>load()),list);
    root.ontoggle=()=>{
      key.value='';key.hidden=true;status.textContent='';
      if(root.open)load();else generation++;
    };
    return root;
  }

  dashboard() {
    const root = projectNode('div', null, 'project-dashboard');
    const { tasks, milestones, sprints, activity } = this.state;
    const done = tasks.filter(task => task.status === 'done');
    const overdue = tasks.filter(task => task.due && task.due < projectDate() && task.status !== 'done');
    const current = projectNode('section');
    current.append(projectNode('h3', 'Project progress'));
    const meters = projectNode('div', null, 'project-meters');
    for (const [label, value] of [['Tasks', tasks.length], ['Done', done.length], ['Overdue', overdue.length],
      ['Progress', tasks.length ? Math.round(100 * done.length / tasks.length) + '%' : '0%']]) {
      const meter = projectNode('div');
      meter.append(projectNode('strong', value), projectNode('small', label)); meters.append(meter);
    }
    current.append(meters);
    if (overdue.length) {
      current.append(projectNode('h4', 'Overdue tasks'));
      overdue.slice(0, 30).forEach(task => current.append(this.card(task)));
    }
    root.append(current);
    const milestone = projectNode('section');
    milestone.append(projectNode('h3', 'Milestones'), projectButton('New milestone', () => this.work.editor.named('milestone')));
    for (const item of milestones) {
      const included = tasks.filter(task => task.milestone === item.id);
      milestone.append(projectButton(item.name + (item.due ? ' · ' + item.due : '') + ' · '
        + included.filter(task => task.status === 'done').length + '/' + included.length,
        () => this.work.editor.named('milestone', item)));
    }
    root.append(milestone, this.sprints(sprints, tasks));
    const log = projectNode('section');
    log.append(projectNode('h3', 'Recent activity'));
    for (const event of activity) log.append(projectNode('p', projectTimestamp(event.happened) + ' · ' + event.summary));
    current.append(projectButton('Project documentation',()=>contextNote({kind:'project',project:this.state.id},()=>this.work.dialog.close())));
    root.append(log,this.deployments());
    return root;
  }

  sprints(sprints, tasks) {
    const block = projectNode('section');
    block.append(projectNode('h3', 'Sprints'), projectButton('New sprint', () => this.work.editor.named('sprint')));
    const velocity = projectNode('div', null, 'project-velocity');
    const max = Math.max(1, ...sprints.map(sprint => this.velocity(sprint, tasks)));
    const closed=sprints.filter(s=>s.end<projectDate()).sort((a,b)=>b.end.localeCompare(a.end)).slice(0,3);
    if(closed.length){
      const avg=closed.reduce((n,s)=>n+this.velocity(s,tasks),0)/closed.length;
      block.append(projectNode('p','Average velocity · '+avg.toFixed(1)+' points across '+closed.length+' latest elapsed sprints (current assignments)'));
    }
    for (const sprint of sprints) {
      const points = this.velocity(sprint, tasks), row = projectNode('div', null, 'project-velocity-row');
      row.append(projectButton(sprint.name, () => this.work.editor.named('sprint', sprint)));
      const bar = projectNode('span', points + ' completed points');
      bar.style.setProperty('--sprint-width', (100 * points / max) + '%');
      row.append(bar, projectButton('Burndown', () => this.burndown(sprint, tasks)), projectButton('Burnup',()=>this.burndown(sprint,tasks,true)));
      velocity.append(row);
      if (sprint.goal) velocity.append(projectNode('p', sprint.goal));
      const planned=tasks.filter(t=>t.sprint===sprint.id).reduce((n,t)=>n+t.points,0);
      if(sprint.capacity){
        const spare=sprint.capacity-planned;
        const capacity=projectNode('p',planned+' / '+sprint.capacity+' points · '+Math.abs(spare)+(spare<0?' over capacity':' available'));
        if(spare<0)capacity.className='overdue';
        velocity.append(capacity);
      }
      if(sprint.retro){
        const retro=projectNode('details');
        retro.append(projectNode('summary','Retrospective'),projectNode('p',sprint.retro));
        velocity.append(retro);
      }
    }
    block.append(velocity); return block;
  }

  velocity(sprint, tasks) {
    return tasks.filter(task => task.sprint === sprint.id && task.completed
      && projectDate(new Date(task.completed)) >= sprint.start && projectDate(new Date(task.completed)) <= sprint.end)
      .reduce((sum, task) => sum + task.points, 0);
  }

  async burndown(sprint, tasks,up=false) {
    let history;
    const project=this.state.id;
    try{history=await this.work.request('sprint_metrics',{id:sprint.id});}
    catch(error){this.work.status.textContent=error.message;return;}
    if(this.state?.id!==project)return;
    const dialog = overlay('project-burndown', '<h2></h2><canvas width="650" height="240"></canvas><div class="canvas-list"></div><button class="btn sm" data-close>Close</button>', 'canvas-detail');
    dialog.querySelector('h2').textContent = sprint.name + (up?' burnup':' burndown');
    dialog.querySelector('[data-close]').onclick = dialog.close;
    const values=[],today=projectDate(),since=projectDate(new Date(history.since));
    const {start,end,events}=history;
    let index=0,scope=0,done=0,total=0;
    const span=Math.max(1,Math.round((Date.parse(end)-Date.parse(start))/86400000));
    const first=since>start?since:start;
    for(let date=projectDay(first);projectDate(date)<=end&&projectDate(date)<=today;date=projectPlus(date,1)){
      const day=projectDate(date);
      while(index<events.length&&projectDate(new Date(events[index].at))<=day){
        scope+=events[index].scope;done+=events[index].done;index++;
      }
      total=Math.max(total,scope);
      values.push({day,scope,done,remaining:up?done:scope-done,offset:Math.round((Date.parse(day)-Date.parse(start))/86400000)});
    }
    const canvas = dialog.querySelector('canvas'), ctx = canvas.getContext('2d'), color = getComputedStyle(canvas);
    const left = 36, top = 20, width = canvas.width - 55, height = canvas.height - 47;
    canvas.setAttribute('aria-label',dialog.querySelector('h2').textContent+' chart. Daily values follow.');
    canvas.style.maxWidth='100%';
    ctx.strokeStyle = color.getPropertyValue('--mute').trim(); ctx.beginPath();
    ctx.moveTo(left, top); ctx.lineTo(left, top + height); ctx.lineTo(left + width, top + height); ctx.stroke();
    function line(field){
      ctx.beginPath();
      for(const row of values){
        const x=left+width*row.offset/span,y=top+height*(1-row[field]/Math.max(1,total));
        ctx.lineTo(x,y);ctx.fillRect(x-1.5,y-1.5,3,3);
      }
      ctx.stroke();
    }
    ctx.setLineDash([5,4]);ctx.fillStyle=ctx.strokeStyle;line('scope');
    ctx.setLineDash([]);ctx.strokeStyle=color.getPropertyValue('--acc').trim();ctx.fillStyle=ctx.strokeStyle;ctx.lineWidth=3;
    line('remaining');
    const list=dialog.querySelector('.canvas-list');
    list.append(projectNode('small','Dashed line shows total scope. Tracking began '+since+'. Values use local calendar days.'));
    for(const row of values)list.append(projectNode('div',row.day+' · '+row.remaining+(up?' completed':' remaining')+' / '+row.scope+' points'));
    if(!values.length)list.append(projectNode('p',start>today?'This sprint has not started.':'No history was recorded during this sprint.'));
    else list.prepend(projectButton('Download daily CSV',()=>{
      const data=['date,scope,done,remaining',...values.map(v=>[v.day,v.scope,v.done,v.scope-v.done].join(','))];
      downloadCanvasFile(new Blob([data.join('\r\n')],{type:'text/csv'}),'sprint-'+sprint.id+'.csv');
    }));

  }
}

function captureTask(value){
  const match=value.trim().match(/^(.+?)\s+(today|tomorrow|next week|in \d{1,3} days?|(?:next )?(?:sunday|monday|tuesday|wednesday|thursday|friday|saturday)|\d{4}-\d\d-\d\d)$/i);
  if(!match)return {title:value.trim(),bucket:'Inbox'};
  const token=match[2].toLowerCase(),now=new Date();
  const day=['sunday','monday','tuesday','wednesday','thursday','friday','saturday'].indexOf(token.replace(/^next /,''));
  const delta=day>=0?((day-now.getDay()+7)%7||7):token==='today'?0:token==='tomorrow'?1:token==='next week'?7:parseInt(token.split(' ')[1]);
  return {title:match[1],due:/^\d/.test(token)?token:projectDate(projectPlus(now,delta)),bucket:'Inbox'};
}

ProjectViews.prototype.planner=function(tasks){
  const work=this.work,el=highhElement,btn=projectButton;
  const bar=(...children)=>el('div',{className:'project-toolbar',children});
  const field=(label,type='text')=>el('input',{attrs:{placeholder:label,'aria-label':label,type}});
  const root=el('section'),tabs=bar(),list=el('div',{className:'project-task-list'});
  const input=field('Capture · e.g. Send proposal tomorrow'),area=el('select',{attrs:{'aria-label':'Filter area'}});
  area.add(new Option('All areas',''));
  for(const name of new Set(tasks.map(t=>t.area).filter(Boolean)))area.add(new Option(name,name));
  area.value=work.planArea||'';
  if(area.selectedIndex<0)area.value='';
  const today=projectDate(),buckets=['Inbox','Anytime','Someday'];
  const choose=(task,bucket)=>work.mutate('plan_task',{...task,bucket});
  const capture=()=>{
    if(!input.value.trim())return;
    if(work.busy)return;
    const task=captureTask(input.value);
    work.planView='Inbox';
    work.planArea='';
    work.mutate('save_task',{task});
  };
  input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();capture();}};
  const filtered=()=>tasks.filter(t=>{
    if(area.value&&area.value!==t.area)return false;
    if(t.status==='done')return work.planView==='Completed';
    if(work.planView==='Today')return (t.due&&t.due<=today)||t.start===today;
    if(work.planView==='Upcoming')return t.due>today||t.start>today;
    if(work.planView==='All open')return true;
    return t.bucket===work.planView;
  });
  const draw=()=>{
    list.replaceChildren();
    for(const button of tabs.children)button.setAttribute('aria-pressed',button.textContent===work.planView);
    for(const task of filtered().sort((a,b)=>(a.due||'z').localeCompare(b.due||'z'))){
      const win=el('details'),name=field('Area'),check=field('New checklist item');
      name.value=task.area;
      const save=(checks=task.checks)=>work.mutate('plan_task',{...task,area:name.value,checks});
      const history=el('div');
      win.append(el('summary',{text:(task.area||'No area')+' · '+task.checks.filter(c=>c.done).length+'/'+task.checks.length+' steps'}),
        bar(name,btn('Set area',()=>save()),check,btn('Add step',()=>save([...task.checks,{title:check.value,done:false}]))));
      task.checks.forEach((c,i)=>{
        const box=el('input',{attrs:{type:'checkbox'}});box.checked=c.done;
        box.onchange=()=>save(task.checks.map((v,j)=>j===i?{...v,done:box.checked}:v));
        win.append(bar(el('label',{children:[box,document.createTextNode(c.title)]}),btn('Remove step',()=>save(task.checks.filter((_,j)=>j!==i)))));
      });
      win.append(bar(...buckets.filter(b=>b!==task.bucket).map(b=>btn('Move to '+b,()=>choose(task,b))),
        btn('Task history',async()=>{
          try{
            const result=await work.request('task_history',{id:task.id});
            history.replaceChildren(...result.events.map(r=>el('p',{text:projectTimestamp(r.happened)+' · '+r.summary})));
            if(!result.events.length)history.textContent='No tracked edits yet.';
          }catch(e){history.textContent=e.message;}
        })),history);
      const row=el('article',{children:[bar(this.taskLink(task),el('small',{text:task.completed?projectTimestamp(task.completed):task.due||'No deadline'}),
        btn(task.status==='done'?'Reopen':'Complete',()=>work.mutate('save_task',{id:task.id,task:{...task,status:task.status==='done'?'todo':'done'}}))),win]});
      row.draggable=true;row.ondragstart=e=>e.dataTransfer.setData('text/highhx-planner',String(task.id));list.append(row);
    }
    if(!list.children.length)list.append(el('p',{text:'No tasks in this view.'}));
  };
  work.planView ||= 'Inbox';
  for(const label of ['Inbox','Today','Upcoming','Anytime','Someday','All open','Completed']){
    const item=btn(label,()=>{work.planView=label;draw();});
    if(buckets.includes(label)){
      item.ondragover=e=>e.preventDefault();
      item.ondrop=e=>{e.preventDefault();const task=tasks.find(t=>t.id===Number(e.dataTransfer.getData('text/highhx-planner')));if(task)choose(task,label);};
    }
    tabs.append(item);
  }
  area.onchange=()=>{work.planArea=area.value;draw();};
  const calendar=btn('Export deadlines (.ics)',()=>{
    const rows=filtered().filter(t=>t.due);
    if(!rows.length){work.status.textContent='No deadlines in this list.';return;}
    const stamp=new Date().toISOString().replace(/[-:]/g,'').slice(0,15)+'Z';
    const lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//HIGHHXAPP//Tasks//EN'];
    for(const t of rows)lines.push('BEGIN:VEVENT','UID:'+t.uid+'@highhxapp','DTSTAMP:'+stamp,'DTSTART;VALUE=DATE:'+t.due.replaceAll('-',''),
      'SUMMARY:'+t.title.replace(/([\\;,])/g,'\\$1').replace(/[\r\n]+/g,'\\n'),'END:VEVENT');
    workspaceDownload([...lines,'END:VCALENDAR',''].join('\r\n'),'deadlines.ics','text/calendar');
  });
  const folder=field('Dedicated synced project folder'),pass=field('Passphrase · 14+ characters','password');
  const sync=btn('Sync tasks',async()=>{
    const secret=pass.value;pass.value='';
    const project=work.project;
    const known=new Map(project.tasks.map(t=>[t.id,t.uid]));
    const fields='uid title description status priority assignee labels start due recurrence points notify_due area bucket checks'.split(' ');
    const local=project.tasks.map(t=>({...Object.fromEntries(fields.map(k=>[k,t[k]])),parent:known.get(t.parent)||null,dependencies:t.dependencies.map(id=>known.get(id))}));
    if(!await confirmBox('Merge all tasks in this project with highhx-tasks.enc? Use one folder per project. Deletions, attachments, comments, milestones and sprint assignments stay local.','Merge'))return;
    sync.disabled=true;
    try{
      const updates=[];
      await mergeShelf(folder.value,secret,local,null,null,async remote=>{
        const result=new Map(local.map(t=>[t.uid,t]));
        for(const r of remote){
          if(!r||typeof r.title!=='string'||!Array.isArray(r.dependencies))throw Error('Invalid remote task.');
          const prior=result.get(r.uid);
          if(prior&&JSON.stringify(prior)===JSON.stringify(r))continue;
          if(prior&&!await confirmBox('Replace local task with shared version? Cancel publishes your local version.\n'+JSON.stringify(r,null,2),'Use shared'))continue;
          updates.push({...r,revision:project.tasks.find(t=>t.uid===r.uid)?.revision});result.set(r.uid,r);
        }
        if(updates.length&&!await confirmBox('Apply '+updates.length+' incoming tasks?\n'+updates.map(t=>t.title).join('\n'),'Apply'))throw Error('Sync cancelled.');
        return [...result.values()];
      },'tasks');
      if(work.project!==project)throw Error('Project changed. Sync again.');
      if(updates.length)await work.mutate('receive_tasks',{updates,confirm:true},true);
      work.status.textContent='Synced project tasks.';
    }catch(e){work.status.textContent=e.message;}
    finally{sync.disabled=false;}
  });
  root.append(tabs,bar(input,btn('Add to Inbox',capture),area,calendar),list,el('details',{children:[el('summary',{text:'Encrypted task sync · one project per folder'}),bar(folder,pass,sync)]}));
  draw();return root;
};
