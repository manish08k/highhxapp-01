/* Project forms keep drafts in the dialog until the server confirms a change. */
class ProjectEditor {
  constructor(workspace) { this.work = workspace; }

  form(id, title, content, saveLabel = 'Save') {
    const dialog = overlay(id, '<h2></h2><form><div class="project-form-fields">' + content
      + '</div><p data-error aria-live="polite"></p><div class="btns">'
      + '<button class="btn sm" type="button" data-close>Close</button>'
      + '<button class="btn pri" type="submit">' + saveLabel + '</button></div></form>', 'project-editor');
    dialog.querySelector('h2').textContent = title;
    const frame = dialog.querySelector('.dlg'), form = dialog.querySelector('form');
    frame.setAttribute('role', 'dialog'); frame.setAttribute('aria-modal', 'true'); frame.setAttribute('aria-label', title);
    dialog.querySelector('[data-close]').onclick = dialog.close;
    form.querySelector('input,textarea,select')?.focus();
    return { dialog, form, error: dialog.querySelector('[data-error]') };
  }

  submit({ dialog, form, error }, callback) {
    let busy = false;
    const close = dialog.close, button = form.querySelector('[type="submit"]');
    dialog.close = () => { if (!busy) close(); };
    form.onsubmit = async event => {
      event.preventDefault();
      if (busy) return;
      busy = true; button.disabled = true; error.textContent = '';
      try {
        await callback(new FormData(form));
        close();
      } catch (failure) { error.textContent = failure.message; }
      finally { busy = false; button.disabled = false; }
    };
  }

  project(entity, templateOptions = []) {
    const editing = Boolean(entity);
    const setup = this.form('project-details', editing ? 'Edit project' : 'New project',
      '<label>Name <input name="name" required maxlength="100"></label>'
      + '<label>Description <textarea name="description" maxlength="12000"></textarea></label>'
      + (!editing && templateOptions.length ? '<label>Template <select name="template"><option value="">Blank project</option></select></label>' : ''),
    editing ? 'Save project' : 'Create project');
    const { form } = setup;
    form.elements.name.value = entity?.name || '';
    form.elements.description.value = entity?.description || '';
    if (!editing && templateOptions.length) {
      for (const template of templateOptions) form.elements.template.add(new Option(template.name, template.id));
      form.elements.template.onchange = () => { form.elements.description.disabled = Boolean(form.elements.template.value); };
    }
    this.submit(setup, async data => {
      const fields = { name: data.get('name'), description: data.get('description') || '' };
      if (editing) await this.work.mutate('edit', fields, true);
      else {
        const template = Number(data.get('template'));
        await this.work.create(template ? 'instantiate' : 'create', { ...fields, template });
      }
    });
    if (editing) this.deleteButton(setup, 'Delete project', 'Delete this project, its tasks and its history?',
      () => this.work.deleteProject());
  }

  options(element, rows, blank, current) {
    element.replaceChildren(new Option(blank, ''));
    for (const row of rows) element.add(new Option(row.name || row.title, String(row.id)));
    element.value = current ? String(current) : '';
  }

  approvals(){
    const project=this.work.project;
    const dialog=overlay('project-approvals','<h2>Shared board approvals</h2><section></section><output role="status"></output><button class="btn" data-close>Close</button>','project-editor');
    dialog.querySelector('[data-close]').onclick=dialog.close;
    const rows=dialog.querySelector('section');
    if(!project.approvals.length)rows.textContent='No pending transitions. Changes to a task invalidate earlier requests.';
    for(const item of project.approvals){
      const row=projectNode('article');
      row.append(projectNode('strong','#'+item.task+' '+item.title),projectNode('p',
        item.status+' → '+item.destination+' · '+item.display+' ('+item.requester.slice(0,8)+') · '+item.requested));
      for(const decision of ['approve','reject'])row.append(RoomUI.button(decision==='approve'?'Approve':'Reject',async()=>{
        try{
          if(this.work.project.id!==project.id)throw Error('Reopen this project.');
          await this.work.mutate('review_transition',{request:item.id,decision},true);
          dialog.close();
        }catch(error){dialog.querySelector('output').textContent=error.message;}
      }));
      rows.append(row);
    }
  }

  workflow(){
    const {revision,rules}=this.work.project.workflow;
    const setup=this.form('project-workflow','Project workflow',
      '<p>Choose which columns can enter each destination. Limits and automatic actions run on entry. Zero removes a limit.</p><section data-rules></section>');
    const getRules=[],setRules=[];
    const project=this.work.project.id;
    for(const [state,title] of Object.entries(PROJECT_STATUSES)){
      const rule=rules[state]||{},group=projectNode('fieldset');
      group.append(projectNode('legend',title));
      const input=(label,type,value)=>{
        const field=projectNode('input'),wrapper=projectNode('label',label);
        field.type=type;
        if(type==='checkbox')field.checked=!!value;else field.value=value??'';
        wrapper.append(field);group.append(wrapper);return field;
      };
      const sources=Object.keys(PROJECT_STATUSES).filter(key=>key!==state).map(key=>[
        key,input('From '+PROJECT_STATUSES[key],'checkbox',!rule.sources||rule.sources.includes(key))]);
      const limit=input('Maximum tasks','number',rule.limit||0);limit.min=0;limit.max=1500;
      const approval=input('Owner approval for shared board moves','checkbox',rule.approval);
      const assignee=input('Require assignee','checkbox',rule.assignee);
      const due=input('Require due date','checkbox',rule.due);
      const dependencies=input('Require completed prerequisites','checkbox',rule.dependencies);
      const assign=input('Assign unassigned tasks to','text',rule.assign);assign.maxLength=100;
      const label=input('Add label','text',rule.label);label.maxLength=45;
      getRules.push(()=>[state,{sources:sources.filter(([,f])=>f.checked).map(([k])=>k),
        limit:+limit.value,approval:approval.checked,assignee:assignee.checked,due:due.checked,dependencies:dependencies.checked,
        assign:assign.value.trim(),label:label.value.trim()}]);
      setRules.push(template=>{
        const r=template[state]||{};
        for(const [key,field] of sources)field.checked=!r.sources||r.sources.includes(key);
        for(const [key,field] of Object.entries({approval,assignee,due,dependencies}))field.checked=!!r[key];
        limit.value=r.limit||0;assign.value=r.assign||'';label.value=r.label||'';
      });
      setup.form.querySelector('[data-rules]').append(group);
    }
    const draft=()=>Object.fromEntries(getRules.map(fn=>fn()));
    const library=projectNode('fieldset'),picker=projectNode('select');
    picker.setAttribute('aria-label','Workflow template');
    let items=[];
    const check=()=>{
      if(this.work.project?.id!==project)throw Error('Reopen the workflow from the original project.');
    };
    const refresh=async name=>{
      check();
      items=await this.work.request('workflow_library');
      picker.replaceChildren(new Option('Choose a saved workflow',''),...items.map(t=>new Option(t.name,t.name)));
      picker.value=name||'';
    };
    const button=(title,fn)=>projectButton(title,async e=>{
      const el=e.currentTarget;el.disabled=true;setup.error.textContent='';
      try{check();await fn(items.find(t=>t.name===picker.value));}
      catch(error){setup.error.textContent=error.message;}
      finally{el.disabled=false;}
    });
    const store=async (name,rules,version)=>{
      if(!name?.trim())return;
      check();
      await this.work.request('store_workflow',{name:name.trim(),rules,version});
      await refresh(name.trim());
    };
    const apply=template=>{
      if(!template)throw Error('Choose a saved workflow first.');
      for(const fill of setRules)fill(template.rules);
    };
    const file=projectNode('input');file.type='file';file.accept='.json';file.hidden=true;
    file.onchange=async()=>{
      try{
        const source=file.files[0];if(!source)return;
        if(source.size>65536)throw Error('Workflow files must be at most 64 KiB.');
        const data=JSON.parse(await source.text());
        if(data.format!=='highhx-workflow-1'||typeof data.name!=='string')throw Error('Invalid workflow file.');
        await store(await promptBox('Import as',data.name,'Import'),data.rules);
      }catch(error){setup.error.textContent=error.message;}
      finally{file.value='';}
    };
    library.append(projectNode('legend','Workflow templates · this vault'),picker,
      button('Load into draft',apply),
      button('Save draft as template',async()=>store(await promptBox('Template name','','Save'),draft())),
      button('Replace',async t=>{
        if(!t)throw Error('Choose a template.');
        if(await confirmBox('Replace '+t.name+' with this draft?','Replace'))await store(t.name,draft(),t.version);
      }),
      button('Delete template',async t=>{
        if(!t)throw Error('Choose a template.');
        if(await confirmBox('Delete '+t.name+' from the vault library?','Delete',true)){
          check();await this.work.request('remove_workflow',{name:t.name,version:t.version});await refresh();
        }
      }),
      button('Export draft',()=>downloadCanvasFile(new Blob([JSON.stringify({format:'highhx-workflow-1',name:picker.value||'Workflow',rules:draft()},null,2)],{type:'application/json'}),'workflow.json')),
      file,button('Import template',()=>file.click()),button('Refresh',()=>refresh()),
      projectNode('p','Load a template to review its rules. Save the workflow to apply them to this project.'));
    setup.form.querySelector('[data-rules]').before(library);
    refresh().catch(error=>setup.error.textContent=error.message);
    this.submit(setup,()=>{check();return this.work.mutate('save_workflow',{revision,rules:draft()},true);});
  }

  task(task, overrides = {}) {
    const project = this.work.project;
    if (!project) return;
    const setup = this.form('project-task-editor', task ? 'Edit task' : 'New task', `
      <label>Title <input name="title" required maxlength="180"></label>
      <label>Description <textarea name="description" maxlength="60000"></textarea></label>
      <div class="project-form-grid">
        <label>Issue type <input name="issue_type" list="issue-types" maxlength="60" required></label>
        <datalist id="issue-types"><option>Initiative</option><option>Epic</option><option>Story</option><option>Task</option><option>Subtask</option><option>Bug</option><option>Feature request</option></datalist>
        <label>Collaborators <input name="collaborators" placeholder="Names separated by commas"></label>
        <label>Estimate in minutes <input name="estimate_minutes" type="number" min="0" max="1000000"></label>
        <label>Development links · one GitHub, GitLab or Bitbucket commit, review or pipeline URL per line
          <textarea name="development_links" maxlength="18030" rows="3"></textarea></label>
        <div data-forge></div>
        <fieldset data-properties></fieldset>
        <label>Status <select name="status"></select></label>
        <label>Priority <select name="priority"></select></label>
        <label>Assignee <input name="assignee" maxlength="100"></label>
        <label>Points <input name="points" type="number" min="0" max="1000" step="1"></label>
        <label>Labels <input name="labels" placeholder="Separate labels with commas"></label>
        <label>Recurrence <select name="recurrence"><option value="">Never</option><option>daily</option>
          <option>weekly</option><option>monthly</option></select></label>
        <label>Start <input name="start" type="date"></label>
        <label>Due <input name="due" type="date"></label>
        <label class="project-check"><input name="notify_due" type="checkbox"> Remind at 9 AM on the due date</label>
        <label>Parent task <select name="parent"></select></label>
        <label>Milestone <select name="milestone"></select></label>
        <label>Sprint <select name="sprint"></select></label>
        <label>Prerequisites <select name="dependencies" multiple size="4"></select></label>
      </div>`, task ? 'Save task' : 'Create task');
    const { form, dialog, error } = setup, fields = form.elements;
    const values = { title: '', description: '', status: 'todo', priority: 'normal', assignee: '',
      points: 0, labels: [], recurrence: '', start: '', due: '', dependencies: [], ...task, ...overrides };
    for (const [key, status] of Object.entries(PROJECT_STATUSES)) fields.status.add(new Option(status, key));
    for(const lane of project.lanes||[]){
      const option=new Option(lane.name+' · '+PROJECT_STATUSES[lane.state],'lane:'+lane.name);
      option.dataset.state=lane.state;fields.status.add(option);
    }
    for (const priority of ['none','low','normal','high','urgent']) fields.priority.add(new Option(priority, priority));
    for (const name of ['title','description','status','priority','assignee','points','recurrence','start','due']) fields[name].value = values[name];
    if((project.lanes||[]).some(x=>x.name===values.lane&&x.state===values.status))fields.status.value='lane:'+values.lane;
    fields.labels.value = values.labels.join(', ');
    fields.issue_type.value=values.issue_type||(values.parent?'Subtask':'Task');
    fields.collaborators.value=(values.collaborators||[]).join(', ');
    fields.development_links.value=(values.development_links||[]).join('\n');
    const forge=form.querySelector('[data-forge]');
    for(const href of values.development_links||[]){
      if(!/^https:\/\/(github\.com|gitlab\.com|bitbucket\.org)\//.test(href))continue;
      const link=projectNode('a',href);link.href=href;link.target='_blank';link.rel='noopener noreferrer';
      const line=projectNode('p');line.append(link);forge.append(line);
    }
    if(task){
      const branch=projectNode('input');branch.readOnly=true;branch.setAttribute('aria-label','Generated branch name');
      const generate=()=>{
        const slug=fields.title.value.normalize('NFKD').toLowerCase().replace(/[^a-z0-9]+/g,'-').slice(0,60).replace(/^-+|-+$/g,'');
        const prefix=/^bug$/i.test(fields.issue_type.value)?'fix':'feature';
        branch.value=prefix+'/hh-'+task.id+(slug?'-'+slug:'');
      };
      generate();fields.title.addEventListener('input',generate);fields.issue_type.addEventListener('input',generate);
      const feedback=projectNode('output');
      forge.append(branch,projectButton('Copy branch name',async()=>{
        try{await navigator.clipboard.writeText(branch.value);feedback.textContent='Branch name copied';}
        catch{branch.focus();branch.select();feedback.textContent='Copy the selected branch name manually.';}
      }),feedback);
    }
    const properties=form.querySelector('[data-properties]'),rows=projectNode('section');
    const keys=new Set(project.tasks.flatMap(t=>Object.keys(t.custom_fields||{})));
    const suggestions=projectNode('datalist');suggestions.id='issue-property-keys';
    for(const key of keys)suggestions.append(new Option(key,key));
    const addProperty=(key='',value='')=>{
      const row=projectNode('div'),name=projectNode('input'),content=projectNode('textarea');
      name.maxLength=64;name.value=key;name.placeholder='Field name';name.setAttribute('list',suggestions.id);
      name.setAttribute('aria-label','Custom field name');
      content.value=value;content.maxLength=500;content.rows=2;content.setAttribute('aria-label','Custom field value');
      row.append(name,content,projectButton('Remove field',()=>row.remove()));rows.append(row);
      if(!key)name.focus();
    };
    properties.append(projectNode('legend','Custom fields'),suggestions,rows,projectButton('Add field',()=>{
      if(rows.children.length>=50){error.textContent='Up to 50 custom fields.';return;}
      addProperty();
    }));
    for(const [key,value] of Object.entries(values.custom_fields||{}))addProperty(key,value);
    const typeList=form.querySelector('#issue-types');
    const known=new Set(Array.from(typeList.options,o=>o.value));
    for(const type of new Set(project.tasks.map(t=>t.issue_type).filter(Boolean))){
      if(!known.has(type))typeList.append(new Option(type,type));
    }
    const people=projectNode('datalist');people.id='issue-people';
    for(const person of new Set(project.tasks.flatMap(t=>[t.assignee,...(t.collaborators||[])]).filter(Boolean)))
      people.append(new Option(person,person));
    form.append(people);fields.assignee.setAttribute('list',people.id);

    fields.estimate_minutes.value=values.estimate_minutes||0;
    fields.notify_due.checked = Boolean(values.notify_due);
    const peers = project.tasks.filter(row => row.id !== task?.id);
    this.options(fields.parent, peers, 'No parent', values.parent);
    this.options(fields.milestone, project.milestones, 'No milestone', values.milestone);
    this.options(fields.sprint, project.sprints, 'No sprint', values.sprint);
    for (const row of peers) fields.dependencies.add(new Option(row.title, String(row.id), false, values.dependencies.includes(row.id)));
    const links=projectNode('fieldset'),outgoing=projectNode('section');
    links.append(projectNode('legend','Issue relationships'),outgoing);
    const linkTypes={related:'Related to',duplicates:'Duplicates',supersedes:'Supersedes',causes:'Causes'};
    const reverse={related:'Related from',duplicates:'Duplicated by',supersedes:'Superseded by',causes:'Caused by'};
    const addLink=link=>{
      const row=projectNode('div'),kind=projectNode('select'),target=projectNode('select');
      kind.setAttribute('aria-label','Relationship');target.setAttribute('aria-label','Linked issue');
      for(const [key,title] of Object.entries(linkTypes))kind.add(new Option(title,key,false,key===link?.kind));
      target.add(new Option('Choose an issue',''));target.required=true;
      for(const peer of peers)target.add(new Option('#'+peer.id+' '+peer.title,peer.id,false,peer.id===link?.target));
      row.append(kind,target,projectButton('Remove relationship',()=>row.remove()));outgoing.append(row);
    };
    for(const link of values.relationships||[])addLink(link);
    links.append(projectButton('Link issue',()=>{
      if(outgoing.children.length>=100){error.textContent='Up to 100 relationships.';return;}
      addLink();
    }));
    if(task)for(const other of peers){
      const references=(other.relationships||[]).filter(r=>r.target===task.id).map(r=>reverse[r.kind]);
      if(other.dependencies.includes(task.id))references.push('Blocks');
      if(other.parent===task.id)references.push('Parent of');
      for(const name of references)links.append(projectNode('p',name+' #'+other.id+' '+other.title+' · '+PROJECT_STATUSES[other.status]));
    }
    const blockers=projectNode('output');
    fields.dependencies.onchange=()=>{
      const selected=new Set(Array.from(fields.dependencies.selectedOptions,o=>Number(o.value)));
      const open=peers.filter(p=>selected.has(p.id)&&p.status!=='done');
      blockers.textContent=open.length?'Unfinished prerequisites · '+open.map(t=>'#'+t.id+' '+t.title).join(', '):'';
    };
    fields.dependencies.onchange();fields.dependencies.after(blockers);
    const forecast=projectNode('output');
    const preview=projectButton('Preview next six due dates',async()=>{
      try{
        const dates=await this.work.request('recurrence_preview',{id:task?.id,due:fields.due.value,recurrence:fields.recurrence.value});
        forecast.textContent='Created on completion · '+dates.join(' · ');
      }catch(e){forecast.textContent=e.message;}
    });
    fields.recurrence.after(preview,forecast);
    fields.recurrence.onchange=fields.due.onchange=()=>{forecast.textContent='';preview.hidden=!fields.recurrence.value;};
    fields.recurrence.onchange();
    error.before(links);
    this.submit(setup, async data => {
      const payload = Object.fromEntries(data);
      for (const key of ['parent','sprint','milestone']) payload[key] = Number(payload[key]) || null;
      payload.points = Number(payload.points || 0);
      const custom=fields.status.selectedOptions[0]?.dataset.state;
      payload.lane=custom?payload.status.slice(5):null;
      if(custom)payload.status=custom;
      payload.estimate_minutes=Number(payload.estimate_minutes);
      payload.development_links=payload.development_links.split('\n').map(v=>v.trim()).filter(Boolean);
      payload.custom_fields=Object.create(null);
      for(const row of rows.children){
        const key=row.querySelector('input').value.trim();
        if(!key||Object.hasOwn(payload.custom_fields,key))throw Error('Each custom field needs a distinct name.');
        payload.custom_fields[key]=row.querySelector('textarea').value;
      }
      payload.collaborators=payload.collaborators.split(',').map(v=>v.trim()).filter(Boolean);
      payload.notify_due = data.has('notify_due');
      payload.dependencies = data.getAll('dependencies').map(Number);
      payload.relationships=Array.from(outgoing.children,row=>({kind:row.children[0].value,target:Number(row.children[1].value)}));
      if(!task&&values.checks){
        payload.checks=values.checks.map(c=>({title:c.title,done:false}));
        payload.area=values.area;payload.bucket=values.bucket;
      }
      payload.labels = payload.labels.split(',').map(label => label.trim()).filter(Boolean);
      if (task) payload.revision = task.revision;
      await this.work.mutate('save_task', { id: task?.id, task: payload }, true);
    });
    if (!task) return;
    this.deleteButton(setup, 'Delete task', 'Delete this task and its comments and attachment references?',
      () => this.work.mutate('delete_task', { id: task.id }, true));

    const details = projectNode('section', null, 'project-task-extras');
    error.before(details);
    error.before(projectButton('Issue documentation',()=>contextNote({kind:'issue',project:project.id,issue:task.id},()=>{
      dialog.close();this.work.dialog.close();
    })));
    const addSub = projectButton('Create subtask', () => { dialog.close(); this.task(null, { parent: task.id }); });
    error.before(projectButton('Save as issue template',async()=>{
      const name=prompt('Template name. Uses saved issue fields and assignees. Dates, links, progress and history are excluded.',task.title.slice(0,100))?.trim();
      if(!name)return;
      const current=this.work.project.issue_templates.find(t=>t.name.toLowerCase()===name.toLowerCase());
      if(current&&!confirm('Replace '+current.name+'?'))return;
      try{
        await this.work.mutate('save_issue_template',{name:current?.name||name,id:task.id,revision:task.revision,version:current?.revision||0},true);
        error.textContent='Template saved in Hierarchy & templates.';
      }catch(failure){error.textContent=failure.message;}
    }));
    error.before(addSub,projectButton('Duplicate task',()=>{
      dialog.close();
      this.task(null,{...task,title:('Copy of '+task.title).slice(0,180),status:'todo'});
    }),projectButton('Link note',()=>{
      switcher({onNote:()=>{
        const field=fields.description;
        field.value+=(field.value?'\n':'')+'[['+cur.path.replace(/\.md$/i,'')+']]';
      }});
    }));
    const render = () => {
      const current = this.work.project?.tasks.find(row => row.id === task.id);
      if (!current || !dialog.isConnected) return;
      const logs=current.worklogs||[];
      const minutes=projectNode('input'),note=projectNode('input');
      minutes.type='number';minutes.min=1;minutes.max=1440;minutes.placeholder='Minutes';
      minutes.setAttribute('aria-label','Minutes spent');note.placeholder='Work performed';note.maxLength=500;
      note.setAttribute('aria-label','Work performed');
      details.replaceChildren(projectNode('h3','Time · '+logs.reduce((n,l)=>n+l.minutes,0)+' / '+(current.estimate_minutes||0)+' estimated minutes'));
      for(const entry of logs)details.append(projectNode('p',projectTimestamp(entry.created)+' · '+entry.minutes+' min · '+entry.note));
      details.append(minutes,note,projectButton('Log time',async()=>{
        try{await this.work.mutate('log_time',{id:task.id,minutes:+minutes.value,note:note.value},true);render();}
        catch(failure){error.textContent=failure.message;}
      }),projectNode('h3','Comments'));
      const watch=this.work.project.watches.find(w=>w.task===task.id);
      const handle=async(action,data)=>{
        try{await this.work.mutate(action,{id:task.id,...data},true);render();}
        catch(failure){error.textContent=failure.message;}
      };
      const activity=projectNode('details'),history=projectNode('section');
      activity.append(projectNode('summary','Issue activity'+(watch?' · '+watch.unread+' unread':'')),history);
      activity.ontoggle=async()=>{
        if(!activity.open)return;
        try{
          const data=await this.work.request('task_history',{id:task.id});
          history.replaceChildren();
          if(!data.events.length)history.textContent='No recorded changes.';
          for(const item of data.events)history.append(projectNode('p',projectTimestamp(item.happened)+' · '+item.summary));
          if(watch?.unread)history.append(projectButton('Mark read',()=>handle('watch_seen',{serial:watch.serial})));
        }catch(failure){history.textContent=failure.message;}
      };
      details.prepend(projectButton(watch?'Stop watching':'Watch issue',()=>handle('watch',{enabled:!watch})),activity);
      for(const note of current.comments){
        const comment=projectNode('article'),body=projectNode('p'),revisions=projectNode('section');
        const identity={comment:note.id,revision:note.revision,original:note.body,created:note.created};
        for(const chunk of note.body.split(/(@\[[^\]\n]{1,100}\])/g))
          body.append(chunk.startsWith('@[')?projectNode('mark',chunk):chunk);
        comment.append(projectNode('small',projectTimestamp(note.created)+(note.revision?' · edited':'')),body);
        comment.append(projectButton('Edit comment',()=>{
          const edit=projectNode('textarea');edit.maxLength=6000;edit.value=note.body;
          edit.setAttribute('aria-label','Edit comment');
          comment.replaceChildren(edit,projectButton('Save comment',()=>handle('edit_comment',{...identity,body:edit.value})),projectButton('Cancel edit',render));edit.focus();
        }),projectButton('Delete comment',()=>{
          if(confirm('Delete this comment and all its versions?'))return handle('delete_comment',identity);
        }));
        if(note.revision)comment.append(projectButton('Previous versions',async()=>{
          try{
            const versions=await this.work.request('comment_history',{id:task.id,comment:note.id});
            revisions.replaceChildren();
            for(const version of versions)revisions.append(projectNode('p','Replaced '+projectTimestamp(version.changed)+' · '+version.body),
              projectButton('Restore version '+version.revision,()=>handle('edit_comment',{...identity,body:version.body})));
          }catch(failure){error.textContent=failure.message;}
        }),revisions);
        details.append(comment);
      }
      const commentEditor = projectNode('textarea');
      commentEditor.setAttribute('aria-label', 'New task comment');
      commentEditor.maxLength = 6000;
      const mention=projectNode('select');mention.setAttribute('aria-label','Insert local mention');
      mention.add(new Option('Mention a project person',''));
      for(const person of people.options)if(!person.value.includes(']'))mention.add(new Option(person.value,person.value));
      mention.onchange=()=>{
        if(!mention.value)return;
        commentEditor.setRangeText('@['+mention.value+'] ',commentEditor.selectionStart,commentEditor.selectionEnd,'end');
        mention.value='';commentEditor.focus();
      };
      details.append(mention,projectNode('small','Mentions appear in Watching on this desktop.'));
      details.append(commentEditor, projectButton('Add comment', async () => {
        const body = commentEditor.value.trim();
        if (!body) return;
        try { await this.work.mutate('comment', { id: task.id, body }, true); render(); }
        catch (failure) { error.textContent = failure.message; }
      }));
      details.append(projectNode('h3', 'Attachments'));
      for (const name of current.attachments) {
        const row = projectNode('div', null, 'project-attachment');
        const link = projectNode('a', name);
        link.href = '/asset/' + encodeURIComponent(name); link.download = name;
        row.append(link, projectButton('Remove', async () => {
          try { await this.work.mutate('detach', { id: task.id, name }, true); render(); }
          catch (failure) { error.textContent = failure.message; }
        }));
        if (/\.(png|jpe?g|webp|bmp|tiff?|gif|avif)$/i.test(name)) {
          const preview=projectNode('img');
          preview.alt=name;preview.hidden=true;preview.style.maxWidth='min(100%,420px)';preview.style.maxHeight='280px';
          preview.onerror=()=>{preview.hidden=true;error.textContent='This image cannot be previewed. Use the file link to download it.';};
          row.append(projectButton('Toggle preview',()=>{
            if(!preview.src)preview.src=link.href;
            preview.hidden=!preview.hidden;
          }),preview);
          row.append(projectButton('Compress copy', async () => {
            const quality = prompt('WebP quality (1–100). Removes metadata and fits within 4096 px.', '82');
            if (quality === null) return;
            try {
              const result = await this.work.request('compress_attachment', {id: task.id, name, quality:Number(quality)});
              await this.work.open(this.work.project.id, false);
              render();
              toast('Saved ' + (result.input-result.output).toLocaleString() + ' bytes');
            } catch (failure) { error.textContent = failure.message; }
          }));
        }
        details.append(row);
      }
      const file = projectNode('input'); file.type = 'file'; file.hidden = true;
      file.multiple=true;
      const add = projectButton('Attach files', () => file.click());
      const project=this.work.project.id;
      const attach=async files=>{
        if(add.disabled||!files.length)return;
        if(files.length>30){error.textContent='Choose up to 30 files.';return;}
        add.disabled=true;
        const names=[];
        try{
          for(const item of files){
            if(this.work.project?.id!==project||!dialog.isConnected)throw Error('Project editor closed.');
            add.textContent='Uploading '+(names.length+1)+' of '+files.length;
            names.push((await upload(item)).name);
          }
          if(this.work.project?.id!==project||!dialog.isConnected)throw Error('Project editor closed.');
          await this.work.mutate('attach_files',{id:task.id,names},true);
          render();
        }catch(failure){
          error.textContent=failure.message+(names.length?' Uploaded assets remain in the vault: '+names.join(', '):'');
        }finally{add.disabled=false;file.value='';add.textContent='Attach files';}
      };
      file.onchange=()=>attach([...file.files]);
      add.ondragover=e=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault();};
      add.ondrop=e=>{e.preventDefault();e.stopPropagation();attach([...e.dataTransfer.files]);};
      add.title='Choose files or drop them here';
      details.append(file, add);
    };
    render();
  }

  deleteButton(setup, label, question, operation) {
    const button = projectButton(label, async () => {
      if (!(await confirmBox(question, 'Delete', true))) return;
      try { await operation(); setup.dialog.close(); }
      catch (error) { setup.error.textContent = error.message; }
    }, 'btn sm danger');
    setup.form.querySelector('.btns').prepend(button);
  }

  named(kind, item) {
    const builtin = kind === 'milestone';
    const label = builtin ? 'milestone' : 'sprint';
    const setup = this.form('project-named-item', (item ? 'Edit ' : 'New ') + label,
      '<label>Name <input name="name" maxlength="100" required></label>'
      + (builtin ? '<label>Due <input name="due" type="date"></label>'
        : '<label>Start <input name="start" type="date" required></label>'
        + '<label>End <input name="end" type="date" required></label>'
        + '<label>Capacity in story points (0 for unlimited) <input name="capacity" type="number" min="0" max="1500000" value="0"></label>'
        + '<label>Retrospective <textarea name="retro" maxlength="16000" placeholder="What worked? What should change next sprint?"></textarea></label>'
        + '<label>Goal <textarea name="goal" maxlength="6000"></textarea></label>'));
    const defaults = builtin ? {} : { start: projectDate(), end: projectDate(projectPlus(new Date(), 13)) };
    const state = { ...defaults, ...item };
    for (const name of Object.keys(state)) {
      const field = setup.form.elements.namedItem(name);
      if (field) field.value = state[name];
    }
    this.submit(setup, async fields => this.work.mutate(kind, { ...Object.fromEntries(fields), ...(!builtin?{capacity:Number(fields.get("capacity"))}:{}), id: item?.id }, true));
    if (item) this.deleteButton(setup, 'Delete ' + label, 'Delete this ' + label + '? Its tasks will remain in the project.',
      () => this.work.mutate('delete_' + kind, { id: item.id }, true));
  }
}
