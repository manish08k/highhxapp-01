class ProjectWorkspace {
  constructor(dialog) {
    this.dialog = dialog;
    this.project = null;
    this.catalog = { projects: [], templates: [] };
    this.view = store.get('projectView', 'dashboard');
    this.calendar = new Date();
    this.editor = new ProjectEditor(this);
    this.views = new ProjectViews(this);
    this.busy = false;
    this.generation = 0;
    this.picker = dialog.querySelector('[data-project-picker]');
    this.status = dialog.querySelector('[data-project-status]');
    this.body = dialog.querySelector('[data-project-content]');
    this.sprint = dialog.querySelector('[data-project-sprint]');
    this.search = dialog.querySelector('[data-project-search]');
  }

  request(action, data = {}) {
    return api('/api/projects', { action, project: this.project?.id, ...data });
  }

  async list() {
    this.catalog = await this.request('list');
    this.picker.replaceChildren(new Option('Choose a project', ''));
    for (const project of this.catalog.projects) this.picker.add(new Option(project.name, String(project.id)));
    this.picker.value = this.project?.id || '';
  }

  async open(id, clearFilters = true) {
    const generation = ++this.generation;
    const loaded = id ? await this.request('load', { project: id }) : null;
    if (generation !== this.generation) return;
    this.project = loaded;
    if(loaded)this.savedQueries();else this.dialog.querySelector('[data-saved-queries]').replaceChildren();
    this.picker.value = loaded?.id || '';
    if (loaded) store.set('lastProject', loaded.id);
    const sprint = clearFilters ? '' : this.sprint.value;
    if (clearFilters) { this.search.value = ''; this.planArea=''; }
    this.sprint.replaceChildren(new Option('All sprints', ''), new Option('Unassigned', 'none'));
    for (const row of (loaded?.sprints || [])) this.sprint.add(new Option(row.name, String(row.id)));
    this.sprint.value = [...this.sprint.options].some(option => option.value === sprint) ? sprint : '';
    this.render();
  }

  async mutate(action, data, propagate = false) {
    if (!this.project || this.busy) {
      if (propagate) throw new Error('Wait for the current project change to finish.');
      return;
    }
    this.busy = true;
    this.status.textContent = 'Saving…';
    const id = this.project.id;
    try {
      await this.request(action, data);
      if (action === 'edit') await this.list();
      await this.open(id, false);
      this.status.textContent = 'Saved';
    } catch (error) {
      this.status.textContent = error.message;
      if (propagate) throw error;
    } finally { this.busy = false; }
  }

  async create(action, data) {
    if (this.busy) throw new Error('Wait for the current project change to finish.');
    this.busy = true;
    try {
      const { id } = await this.request(action, data);
      await this.list(); await this.open(id);
      this.status.textContent = 'Project saved';
    } finally { this.busy = false; }
  }

  async deleteProject() {
    if (this.busy) throw new Error('Wait for the current project change to finish.');
    this.busy = true;
    try {
      await this.request('delete_project');
      this.project = null;
      await this.list(); await this.open(this.catalog.projects[0]?.id);
      this.status.textContent = 'Project deleted';
    } finally { this.busy = false; }
  }

  filters() {
    const sprint=this.sprint.value;
    let predicate;
    try{
      predicate=issuePredicate(this.search.value,this.project);
      this.search.removeAttribute('aria-invalid');
      this.dialog.querySelector('[data-query-error]').textContent='';
    }catch(error){
      this.search.setAttribute('aria-invalid','true');
      this.dialog.querySelector('[data-query-error]').textContent=error.message;
      return [];
    }
    return this.project.tasks.filter(task=>(!sprint||(sprint==='none'?!task.sprint:task.sprint===Number(sprint)))&&predicate(task));
  }

  savedQueries(){
    const select=this.dialog.querySelector('[data-saved-queries]'),key='issue-filters-'+this.project.id;
    const rows=store.get(key,[]);
    select.replaceChildren(new Option('Saved filters',''));
    rows.forEach((row,i)=>select.add(new Option(row.name,i)));
    select.onchange=()=>{
      if(!select.value)return;
      const row=rows[Number(select.value)];
      this.search.value=row.query;this.sprint.value=row.sprint;
      if(this.sprint.selectedIndex<0)this.sprint.value='';
      this.render();
    };
    this.dialog.querySelector('[data-save-filter]').onclick=async()=>{
      try{
        issuePredicate(this.search.value,this.project);
        const query=this.search.value,sprint=this.sprint.value,id=this.project.id;
        const name=(await promptBox('Filter name','','Save'))?.trim();
        if(!name||this.project?.id!==id)return;
        if(rows.some(r=>r.name===name)&&!await confirmBox('Replace this filter?','Replace'))return;
        if(!store.set(key,[{name,query,sprint},...rows.filter(r=>r.name!==name)]))throw Error('Could not save filter.');
        this.savedQueries();
      }catch(error){this.status.textContent=error.message;}
    };
    this.dialog.querySelector('[data-delete-filter]').onclick=async()=>{
      if(!select.value)return;
      const index=Number(select.value);
      if(await confirmBox('Delete filter '+rows[index].name+'?','Delete')){
        if(!store.set(key,rows.filter((r,i)=>i!==index)))this.status.textContent='Could not delete filter.';
        this.savedQueries();
      }
    };
  }

  render() {
    const project = this.project;
    this.body.replaceChildren();
    this.dialog.querySelectorAll('[data-project-required]').forEach(button => { button.disabled = !project; });
    this.dialog.querySelectorAll('[data-view]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.view === this.view));
    });
    if (!project) {
      this.body.append(projectNode('p', 'Create or open a project to work on tasks.'));
      return;
    }
    const heading = projectNode('header', null, 'project-heading');
    heading.append(projectNode('h2', project.name));
    const unread=(project.watches||[]).reduce((n,w)=>n+w.unread,0);
    this.dialog.querySelector('[data-view="watches"]').textContent='Watching'+(unread?' ('+unread+')':'');
    if (project.description) heading.append(projectNode('p', project.description));
    this.body.append(heading);
    const available = {
      watches:()=>this.views.watches(),
      hierarchy:()=>this.views.hierarchy(this.filters()),
      sprintplan:()=>this.views.sprintPlan(this.filters()),
      releases:()=>this.views.releases(this.filters()),
      portfolio: () => this.views.portfolio(),
      reports: () => this.views.reports(this.filters()),
      planner: () => this.views.planner(this.filters()),
      dashboard: () => this.views.dashboard(), board: () => this.views.board(this.filters()),
      list: () => this.views.list(this.filters()), calendar: () => this.views.calendar(this.filters()),
      timeline: () => this.views.timeline(this.filters()), dependencies: () => this.views.dependencies(this.filters()),
    };
    this.body.append((Object.hasOwn(available, this.view) ? available[this.view] : available.dashboard)());
  }

  async importIssues(file){
    if(!file)return;
    try{
      if(file.size>4000000)throw Error('Issue CSV is limited to 4 MB.');
      const csv=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
      const summary=await this.request('preview_issue_csv',{csv});
      const name=await promptBox('New project for '+summary.format+' issues',file.name.replace(/\.csv$/i,'').slice(0,100),'Review');
      if(!name?.trim())return;
      const detail=Object.entries(summary.counts).map(([key,n])=>PROJECT_STATUSES[key]+' '+n).join(' · ');
      if(!await confirmBox([detail,...summary.warnings,'Imports core fields and parent relationships. Attachments, comments, history and other columns are excluded. Keep your source export.'].join('\n'),'Import issues'))return;
      await this.create('import_issue_csv',{csv,name:name.trim()});
    }catch(error){this.status.textContent=error.message;}
  }

  async import(file) {
    if (!file) return;
    try {
      if (file.size > 12 * 1024 * 1024) throw new Error('Project JSON is limited to 12 MiB');
      const data = JSON.parse(await file.text());
      await this.create('import', { document: data.project || data });
    } catch (error) { this.status.textContent = error.message; }
  }

  async export() {
    if (!this.project) return;
    try {
      const exported = await this.request('export');
      const blob = new Blob([JSON.stringify({ format: 'highhx-project', version: 1, ...exported }, null, 2)],
        { type: 'application/json' });
      downloadCanvasFile(blob, this.project.name.replace(/[^\w-]+/g, '-') + '.project.json');
      this.status.textContent = 'Exported project data';
    } catch (error) { this.status.textContent = error.message; }
  }

  async template() {
    if (!this.project) return;
    const name = await promptBox('Name for this project template', this.project.name, 'Save template');
    if (!name) return;
    try {
      await this.mutate('template', { name }, true);
      await this.list();
      this.status.textContent = 'Template saved';
    } catch (error) { this.status.textContent = error.message; }
  }
}

async function openProjectWorkspace(options = {}) {
  if (D.role && D.role !== 'owner') return;
  if ($('#project-workspace')) {
    for (const button of $('#project-workspace').querySelectorAll('[data-view]'))
      if(button.dataset.view===options.view)button.click();
    return;
  }
  const dialog = overlay('project-workspace', `
    <header class="knowledge-head"><h2>Projects</h2>
      <label>Workspace layout <select data-layout><option value="advanced">Advanced</option><option value="minimal">Minimal</option></select></label>
      <label>Project <select aria-label="Project" data-project-picker></select></label>
      <button class="btn sm" data-action="new">New project</button>
      <button class="btn sm" data-action="edit" data-project-required>Project settings</button>
      <button class="btn sm" data-action="issues">Import Jira / Linear CSV</button>
      <input type="file" accept=".csv" data-issues-file hidden>
      <button class="btn sm" data-action="import">Import JSON</button>
      <button class="btn sm" data-action="export" data-project-required>Export JSON</button>
      <button class="btn sm" data-action="template" data-project-required>Save as template</button>
      <button class="btn sm" data-action="close">Close</button>
    </header>
    <div class="project-toolbar" aria-label="Project views">
      <button class="btn sm" data-view="dashboard">Dashboard</button><button class="btn sm" data-view="board">Board</button>
      <button class="btn sm" data-view="watches">Watching</button>
      <button class="btn sm" data-view="hierarchy">Hierarchy &amp; templates</button>
      <button class="btn sm" data-view="planner">Planner</button><button class="btn sm" data-view="list">Tasks</button><button class="btn sm" data-view="calendar">Calendar</button>
      <button class="btn sm" data-view="timeline">Gantt timeline</button><button class="btn sm" data-view="dependencies">Dependencies</button>
      <button class="btn sm" data-view="sprintplan">Sprint planning</button>
      <button class="btn sm" data-view="releases">Release roadmap</button>
      <button class="btn sm" data-view="portfolio">Portfolio</button>
      <button class="btn sm" data-view="reports">Reports &amp; bulk edit</button>
      <details><summary>Query help</summary><p>Combine terms with AND, OR, NOT and parentheses. Try (status:doing OR is:blocked) points&gt;=3 -label:deferred. Use due&lt;today, logged&gt;60, field.team:design, has:file, comment~review or sprint:"Release 2". Keep operators next to their values.</p></details>
      <select data-saved-queries data-project-required aria-label="Saved filters"></select>
      <button class="btn sm" data-save-filter data-project-required>Save filter</button>
      <button class="btn sm" data-delete-filter data-project-required>Delete filter</button>
      <output data-query-error role="status"></output>
      <label>Find tasks <input maxlength="1000" data-project-search title='Try status:doing priority:high assignee:"Sam Lee" label:design before:2027-01-01'></label>
      <label>Sprint <select aria-label="Filter by sprint" data-project-sprint></select></label>
      <button class="btn sm" data-action="approvals" data-project-required>Approvals</button>
      <button class="btn sm" data-action="workflow" data-project-required>Workflow</button>
      <button class="btn sm" data-action="channel" data-project-required>Private project channel</button>
      <button class="btn sm" data-action="meet" data-project-required>Start meeting</button>
      <button class="btn pri" data-action="task" data-project-required>New task</button>
    </div>
    <div class="project-content" data-project-content></div><p aria-live="polite" data-project-status></p>
    <input type="file" accept=".json" data-project-import hidden>
  `, 'project-dialog');
  const frame = dialog.querySelector('.dlg');
  frame.setAttribute('role', 'dialog'); frame.setAttribute('aria-modal', 'true'); frame.setAttribute('aria-label', 'Projects');
  const work = new ProjectWorkspace(dialog);
  const dismiss = dialog.close;
  dialog.close = () => { if (!work.busy) { dismiss(); $('#fProjects').focus(); } };
  const layout=dialog.querySelector('[data-layout]');
  const minimalViews=new Set(['board','list','calendar','dashboard','sprintplan','hierarchy','watches']);
  const applyLayout=()=>{
    const minimal=layout.value==='minimal';
    for(const node of dialog.querySelectorAll('[data-view]'))node.hidden=minimal&&!minimalViews.has(node.dataset.view);
    for(const node of dialog.querySelectorAll('[data-action="issues"],[data-action="import"],[data-action="export"],[data-action="template"],[data-action="approvals"],[data-action="workflow"],[data-delete-filter],[data-save-filter],[data-saved-queries]'))node.hidden=minimal;
    if(minimal&&!minimalViews.has(work.view))work.view='list';
  };
  layout.value=store.get('agile-layout','advanced');
  layout.onchange=()=>{store.set('agile-layout',layout.value);applyLayout();work.render();};
  applyLayout();
  const actions = {
    approvals: () => work.editor.approvals(),
    workflow: () => work.editor.workflow(),
    channel: () => openCollaboration(work.project,null,true).catch(error=>work.status.textContent=error.message),
    meet: () => openCollaboration(work.project).catch(error=>work.status.textContent=error.message),
    new: () => work.editor.project(null, work.catalog.templates), edit: () => work.editor.project(work.project),
    issues:()=>dialog.querySelector('[data-issues-file]').click(),
    import: () => dialog.querySelector('[data-project-import]').click(), export: () => work.export(),
    template: () => work.template(), close: () => dialog.close(), task: () => work.editor.task(null,
      work.sprint.value && work.sprint.value !== 'none' ? { sprint: Number(work.sprint.value) } : {}),
  };
  dialog.onclick = event => {
    const view = event.target.closest('[data-view]');
    if (view) { work.view = view.dataset.view; store.set('projectView', work.view); work.render(); }
    const action = event.target.closest('[data-action]');
    if (action && !action.disabled) actions[action.dataset.action]?.();
  };
  work.search.oninput = () => work.render();
  work.sprint.onchange = () => work.render();
  work.picker.onchange = async () => {
    if (work.busy) { work.picker.value = work.project?.id || ''; return; }
    try { await work.open(Number(work.picker.value) || null); }
    catch (error) { work.status.textContent = error.message; }
  };
  dialog.querySelector('[data-issues-file]').onchange=event=>{
    work.importIssues(event.target.files[0]);event.target.value='';
  };
  dialog.querySelector('[data-project-import]').onchange = event => {
    work.import(event.target.files[0]); event.target.value = '';
  };
  if(options.view)work.view=options.view;
  work.render();
  try {
    await work.list();
    const last = options.project || store.get('lastProject');
    await work.open(work.catalog.projects.find(project => project.id === last)?.id || work.catalog.projects[0]?.id);
    if(options.task){
      const task=work.project?.tasks.find(t=>t.id===options.task);
      if(task)work.editor.task(task);
      else work.status.textContent='Task unavailable';
    }
  } catch (error) { work.status.textContent = error.message; }
}
$('#fProjects').onclick = openProjectWorkspace;
// Compile a bounded expression once per filter change, without evaluating user code.
function issuePredicate(text,project){
  if(text.length>1000)throw Error('Use at most 1000 characters.');
  const tokens=text.toLowerCase().match(/(?:[^"\s()]|"[^"]*")+|[()]|"/gu)||[];
  if(tokens.includes('"'))throw Error('Close the quoted phrase.');
  if(tokens.length>120)throw Error('Use fewer than 120 search terms.');
  if(!tokens.length)return ()=>true;
  const byId=new Map(project.tasks.map(t=>[t.id,t]));
  const today=projectDate();
  let at=0;
  const invalid=()=>{throw Error('Expected a search term at position '+(at+1)+'.');};
  const compile=token=>{
    const negative=token.startsWith('-'),raw=token.slice(negative?1:0);
    const clean=raw.replaceAll('"','');
    const op=raw.match(/^([\w.-]+)(!=|>=|<=|=|>|<|:|~)(.*)$/);
    if(!op)return t=>negative!==[t.title,t.description,t.assignee,...t.labels].some(v=>v.toLowerCase().includes(clean));
    const [,name,operator,arg]=op;
    if(!arg)invalid();
    const value=arg.replaceAll('"','');
    const numeric=['id','parent','points','estimate','logged'].includes(name);
    const dates=['due','start','completed','created','before','after'].includes(name);
    const expected=dates&&value==='today'?today:value;
    if(numeric&&(!/^\d+$/.test(value)||!Number.isSafeInteger(+value)))throw Error('Use an integer for '+name+'.');
    if(dates&&(!/^\d{4}-\d\d-\d\d$/.test(expected)||!Number.isFinite(Date.parse(expected))||new Date(expected).toISOString().slice(0,10)!==expected))
      throw Error('Use YYYY-MM-DD or today for '+name+'.');
    const fields={
      type:t=>t.issue_type||'Task',label:t=>t.labels,collaborator:t=>t.collaborators||[],
      comment:t=>t.comments.map(c=>c.body),file:t=>t.attachments,
      sprint:t=>project.sprints.find(s=>s.id===t.sprint)?.name,
      milestone:t=>project.milestones.find(s=>s.id===t.milestone)?.name,
      before:t=>t.due,after:t=>t.due,estimate:t=>t.estimate_minutes||0,
      logged:t=>t.worklogs.reduce((sum,w)=>sum+w.minutes,0),
      is:t=>[t.status!=='done'&&t.due&&t.due<today?'overdue':'',!t.assignee?'unassigned':'',
        t.dependencies.some(id=>byId.get(id)?.status!=='done')?'blocked':'',t.status==='done'?'closed':'open'].filter(Boolean),
      has:t=>['due','parent','sprint','milestone'].filter(k=>t[k]).concat(
        t.attachments.length?['file']:[],t.comments.length?['comment']:[],t.dependencies.length?['dependency']:[])
    };
    let get;
    if(Object.hasOwn(fields,name))get=fields[name];
    else if(['id','status','priority','assignee','parent','points','due','start','created','completed','title','description'].includes(name))get=t=>t[name];
    else if(name.startsWith('field.'))get=t=>Object.entries(t.custom_fields||{}).find(([k])=>k.toLowerCase()===name.slice(6))?.[1];
    else return t=>negative!==[t.title,t.description,t.assignee,...t.labels].some(v=>v.toLowerCase().includes(clean));
    const test=v=>{
      if(v==null||dates&&!v)return false;
      let left=numeric?Number(v):String(v).toLowerCase();
      if(dates)left=left.slice(0,10);
      const right=numeric?Number(expected):expected;
      if(name==='before'||operator==='<')return left<right;
      if(name==='after'||operator==='>')return left>right;
      if(operator==='>=')return left>=right;
      if(operator==='<=')return left<=right;
      if(operator==='~')return String(left).includes(expected);
      return left===right;
    };
    return t=>{
      const target=get(t),matches=Array.isArray(target)?target.some(test):test(target);
      return negative!==(operator==='!='?!matches:matches);
    };
  };
  function atom(){
    if(tokens[at]==='not'){at++;const x=atom();return t=>!x(t);}
    if(tokens[at]==='('){
      at++;const x=or();
      if(tokens[at++]!==')')throw Error('Close the query group.');
      return x;
    }
    if(!tokens[at]||['and','or',')'].includes(tokens[at]))invalid();
    return compile(tokens[at++]);
  }
  function and(){
    const parts=[atom()];
    while(at<tokens.length&&!['or',')'].includes(tokens[at])){
      if(tokens[at]==='and')at++;
      parts.push(atom());
    }
    return t=>parts.every(fn=>fn(t));
  }
  function or(){
    const parts=[and()];
    while(tokens[at]==='or'){at++;parts.push(and());}
    return t=>parts.some(fn=>fn(t));
  }
  const root=or();if(at!==tokens.length)invalid();return root;
}
