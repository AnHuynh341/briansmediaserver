/* Verified-admin video queue; no storage keys in browser. */
(() => {
    const host = document.querySelector('#adminModal .modal-content');
    if (!host) return;
    const section = document.createElement('section');
    section.id = 'videoDownloadManager';
    section.className = 'vq-manager';
    section.setAttribute('aria-labelledby','vqHeading');
    section.innerHTML = `
      <header class="vq-header">
        <h3 id="vqHeading">Download Manager</h3>
        <span id="vqWorker" class="vq-worker" role="status" data-state="checking">Connecting…</span>
      </header>
      <form id="vqForm" class="vq-form">
        <label class="vq-field">YouTube URL
          <input name="url" type="url" required placeholder="https://www.youtube.com/watch?…" autocomplete="off" spellcheck="false" inputmode="url">
        </label>
        <label class="vq-check"><input name="auto_title" type="checkbox" checked><span>Use original YouTube title</span></label>
        <label id="vqTitleRow" class="vq-field" hidden>Video title
          <input name="title" type="text" maxlength="300" placeholder="Enter video title">
        </label>
        <label class="vq-field">Destination channel
          <span class="vq-select"><select id="vqChannels"><option value="">+ New channel</option></select></span>
        </label>
        <label id="vqNewChannelRow" class="vq-field">New channel name
          <input name="channel_name" type="text" maxlength="150" required placeholder="Enter channel name">
        </label>
        <fieldset class="vq-resolution"><legend>Maximum resolution</legend>
          <div class="vq-radio-options">
            <label><input type="radio" name="quality" value="360"><span>360p</span></label>
            <label><input type="radio" name="quality" value="480"><span>480p</span></label>
            <label><input type="radio" name="quality" value="720" checked><span>720p</span></label>
          </div>
        </fieldset>
        <label class="vq-check"><input name="subtitles" type="checkbox" checked><span>Download available subtitles</span></label>
        <label id="vqLanguagesRow" class="vq-field">Subtitle languages
          <input name="languages" type="text" value="en" placeholder="en,ja" autocomplete="off" spellcheck="false">
        </label>
        <button type="submit" class="vq-primary" disabled>Add to queue</button>
        <button type="button" id="vqReset" class="vq-secondary" hidden>Discard edit</button>
      </form>
      <p id="vqStatus" class="vq-message" role="status" aria-live="polite" hidden></p>
      <div class="vq-queue">
        <div class="vq-queue-header">
          <h4>Download queue <span id="vqCount" class="vq-count"></span></h4>
          <button id="vqRefresh" class="vq-secondary vq-refresh" type="button" aria-label="Refresh queue"><i class="fas fa-sync-alt" aria-hidden="true"></i> Refresh</button>
        </div>
        <div id="vqList" class="vq-list"><p class="vq-empty">Loading queue…</p></div>
      </div>`;
    host.insertBefore(section,host.querySelector('.modal-actions'));
    const $ = id => section.querySelector('#'+id);
    const form = $('vqForm'), status = $('vqStatus');
    const endpoint = 'https://queue.anhuynh341.online';
    let edit = null, busy = false, lastAuth = '';
    let knownPublished = null, channelsInitialized = false, submitting = false, refreshTask = null;
    const submit = form.querySelector('[type=submit]');
    function allowed() {
        return typeof currentUserRole !== 'undefined' && currentUserRole === 'admin' &&
            currentAuthMode === 'verified-admin' && currentUserAuthId === APPWRITE_ADMIN_USER_ID;
    }
    function channels() {
        const select = $('vqChannels');
        const selected = select.value;
        const groups = typeof YOUTUBE_CHANNELS !== 'undefined' ? YOUTUBE_CHANNELS : [];
        const options = groups.map(g => new Option(g.name || g.id,g.id));
        options.push(new Option('+ New channel',''));
        // Avoid rebuilding a native dropdown while the user is selecting.
        const current = Array.from(select.options);
        if (current.length !== options.length || options.some((o,i)=>o.value!==current[i]?.value || o.text!==current[i]?.text)) {
            select.replaceChildren(...options);
            select.value = !channelsInitialized && groups.length ? groups[0].id : selected;
            if (select.selectedIndex < 0) select.value = '';
        }
        if (groups.length) channelsInitialized = true;
        syncForm();
    }
    function syncForm() {
        const manual = !form.elements.auto_title.checked;
        $('vqTitleRow').hidden = !manual;
        form.elements.title.required = manual;
        form.elements.title.disabled = !manual;
        const isNew = !$('vqChannels').value;
        $('vqNewChannelRow').hidden = !isNew;
        form.elements.channel_name.required = isNew;
        form.elements.channel_name.disabled = !isNew;
        const subtitles = form.elements.subtitles.checked;
        $('vqLanguagesRow').hidden = !subtitles;
        form.elements.languages.disabled = !subtitles;
        submit.disabled = submitting || !form.checkValidity();
    }
    $('vqChannels').onchange = syncForm;
    form.elements.auto_title.onchange = syncForm;
    form.elements.subtitles.onchange = syncForm;
    form.addEventListener('input',syncForm);
    function message(value='',error=false) {
        status.textContent=value;
        status.hidden=!value;
        status.dataset.kind=error?'error':'info';
    }
    async function api(path,method='GET',data) {
        if (!allowed()) throw new Error('Verified administrator required');
        const target = endpoint;
        const user = await account.get();
        if (!isVerifiedAdminAccount(user)) throw new Error('Verified administrator required');
        const jwt = (await account.createJWT()).jwt;
        const response = await fetch(target+path,{method,credentials:'omit',headers:{
            Authorization:'Bearer '+jwt,'Content-Type':'application/json'
        },body:data===undefined?undefined:JSON.stringify(data)});
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Queue request failed');
        return result;
    }
    function reset() {
        const selected = $('vqChannels').value;
        edit = null; form.reset();
        $('vqChannels').value=selected || $('vqChannels').options[0]?.value || '';
        syncForm(); $('vqReset').hidden = true;
        submit.textContent='Add to queue';
    }
    $('vqReset').onclick=reset;
    function render(data) {
        const worker = $('vqWorker');
        worker.textContent=data.worker_online?'Worker online':'Worker offline';
        worker.dataset.state=data.worker_online?'online':'offline';
        worker.title=data.worker_online?'Ready to process queued videos':'Jobs remain queued until the worker reconnects';
        const published = new Set(data.jobs.filter(j=>j.state==='published').map(j=>j.id));
        if (knownPublished === null || [...published].some(id=>!knownPublished.has(id))) {
            if (typeof refreshLiveVideoCatalog === 'function') void refreshLiveVideoCatalog();
        }
        knownPublished = published;
        const list=$('vqList'); list.replaceChildren();
        const active=data.jobs.filter(j=>['working','queued','failed'].includes(j.state)).length;
        $('vqCount').textContent=active ? String(active) : '';
        if (!data.jobs.length) {
            const empty=document.createElement('p');empty.className='vq-empty';
            empty.textContent='No downloads yet. Add a video above to get started.';
            list.append(empty);
        }
        for (const j of data.jobs.slice().reverse()) {
            const row=document.createElement('article');row.className='vq-job';
            const top=document.createElement('div');top.className='vq-job-top';
            const title=document.createElement('strong');title.textContent=j.title || 'Original YouTube title';
            const state=document.createElement('span');state.className='vq-job-state';state.dataset.state=j.state;
            state.textContent=(j.state==='working'?j.stage:j.state).replaceAll('_',' ');
            top.append(title,state);
            const detail=document.createElement('div');detail.className='vq-job-meta';
            const group=(typeof YOUTUBE_CHANNELS!=='undefined'?YOUTUBE_CHANNELS:[]).find(g=>g.id===j.channel);
            detail.textContent=(group?.name || j.channel_name || j.channel)+' · '+j.quality+'p max';
            row.append(top,detail);
            if(j.detail){
                const progress=document.createElement('p');progress.className='vq-job-detail';progress.textContent=j.detail;row.append(progress);
            }
            const actions=document.createElement('div');actions.className='vq-job-actions';row.append(actions);
            function button(label,fn) {
                const b=document.createElement('button');b.type='button';b.textContent=label;b.className='vq-secondary';
                b.onclick=async()=>{try{await fn();}catch(e){message(e.message,true);}};
                actions.append(b);
            }
            if (j.state==='queued') {
                if (!j.retried) button('Edit',()=>{
                    edit=j;
                    for(const key of ['url','title','channel_name','quality','languages']) form.elements[key].value=j[key] || '';
                    $('vqChannels').value=j.channel;
                    if (!$('vqChannels').value) form.elements.channel_name.value=j.channel_name || '';
                    form.elements.auto_title.checked=j.auto_title === true;
                    form.elements.subtitles.checked=j.subtitles;
                    syncForm();
                    $('vqReset').hidden=false;submit.textContent='Save changes';
                    form.scrollIntoView({block:'nearest',behavior:'smooth'});
                });
                button('Cancel',async()=>{if(confirm('Cancel queued video?')){await api('/jobs/'+j.id+'/cancel','POST',{});await refresh();}});
            }
            if(j.state==='failed') button('Retry',async()=>{await api('/jobs/'+j.id+'/retry','POST',{});await refresh();});
            list.append(row);
        }
    }
    async function refresh() {
        if (refreshTask) return refreshTask;
        if (busy || !allowed()) return;
        busy=true;
        refreshTask = (async()=>{
            try{channels();render(await api('/jobs'));}catch(e){$('vqWorker').textContent='Connection unavailable';$('vqWorker').dataset.state='offline';message(e.message,true);}
            finally{busy=false;refreshTask=null;}
        })();
        return refreshTask;
    }
    $('vqRefresh').onclick=refresh;
    form.onsubmit=async e=>{
        e.preventDefault();
        if(submitting) return;
        submitting=true;syncForm();message();
        try{
            if(refreshTask) await refreshTask;
            busy=true;
            const data=Object.fromEntries(new FormData(form));
            data.auto_title=form.elements.auto_title.checked;
            data.channel=$('vqChannels').value;
            data.subtitles=form.elements.subtitles.checked;data.quality=Number(data.quality);
            if(edit && data.url===edit.url && (data.channel===edit.channel ||
                (!data.channel && data.channel_name===edit.channel_name))) data.video_id=edit.video_id;
            render(await api(edit===null?'/jobs':'/jobs/'+edit.id,edit===null?'POST':'PATCH',data));
            const wasEditing = edit !== null;
            reset();message(wasEditing?'Changes saved.':'Video added to queue.');
        }catch(e){message(e.message,true);}finally{submitting=false;busy=false;syncForm();}
    };
    setInterval(()=>{
        const modal=document.getElementById('adminModal');
        if(!allowed()){section.hidden=true;$('vqList').replaceChildren();if(lastAuth){reset();lastAuth='';knownPublished=null;channelsInitialized=false;message();}return;}
        section.hidden=false;lastAuth='admin';
        if(!modal.classList.contains('hidden') && !document.hidden) refresh();
    },10000);
    section.hidden=!allowed();
    syncForm();
    document.getElementById('navAdminPanel')?.addEventListener('click',()=>{section.hidden=!allowed();channels();refresh();});
})();
