/* Verified-admin video queue; no storage keys in browser. */
(() => {
    const host = document.querySelector('#adminModal .modal-content');
    if (!host) return;
    const section = document.createElement('section');
    section.className = 'admin-cover-tools';
    section.style.cssText = 'display:grid;gap:8px;margin:16px 0;min-width:0';
    section.innerHTML = '<h3>Download Manager</h3><small>Queue authorized video downloads for your workstation (720p maximum, no video encoding).</small>'+
      '<small>Queue server: queue.anhuynh341.online</small>'+
      '<form id="vqForm" style="display:grid;gap:8px">'+
      '<label>YouTube URL<input name="url" type="url" required></label>'+
      '<label><input name="auto_title" type="checkbox" checked> Use original YouTube title</label>'+
      '<label id="vqTitleRow" hidden>Video title<input name="title" maxlength="300"></label>'+
      '<label>Existing channel<select id="vqChannels"><option value="">New / custom channel</option></select></label>'+
      '<label id="vqNewChannelRow">New channel name<input name="channel_name" maxlength="150" required></label>'+
      '<label>Maximum resolution<select name="quality"><option value="720">720p</option><option value="480">480p</option><option value="360">360p</option></select></label>'+
      '<label><input name="subtitles" type="checkbox" checked> Download available subtitles</label>'+
      '<label>Subtitle languages<input name="languages" value="en" placeholder="en,ja"></label>'+
      '<button type="submit">Add to queue</button><button type="button" id="vqReset" hidden>Discard edit</button></form>'+
      '<button id="vqRefresh" type="button">Refresh queue</button><small id="vqStatus" aria-live="polite"></small>'+
      '<div id="vqList" style="display:grid;gap:8px;max-height:380px;overflow:auto"></div>';
    host.insertBefore(section,host.querySelector('.modal-actions'));
    const $ = id => section.querySelector('#'+id);
    const form = $('vqForm'), status = $('vqStatus');
    const endpoint = 'https://queue.anhuynh341.online';
    let edit = null, busy = false, lastAuth = '';
    let knownPublished = null;
    function allowed() {
        return typeof currentUserRole !== 'undefined' && currentUserRole === 'admin' &&
            currentAuthMode === 'verified-admin' && currentUserAuthId === APPWRITE_ADMIN_USER_ID;
    }
    function channels() {
        const select = $('vqChannels');
        const selected = select.value;
        const groups = typeof YOUTUBE_CHANNELS !== 'undefined' ? YOUTUBE_CHANNELS : [];
        select.replaceChildren(new Option('New / custom channel',''));
        groups.forEach(g => select.add(new Option(g.name || g.id,g.id)));
        select.value = selected;
        syncForm();
    }
    function syncForm() {
        const manual = !form.elements.auto_title.checked;
        $('vqTitleRow').hidden = !manual;
        $('vqTitleRow').style.display = manual ? '' : 'none';
        form.elements.title.required = manual;
        form.elements.title.disabled = !manual;
        const isNew = !$('vqChannels').value;
        $('vqNewChannelRow').hidden = !isNew;
        $('vqNewChannelRow').style.display = isNew ? '' : 'none';
        form.elements.channel_name.required = isNew;
        form.elements.channel_name.disabled = !isNew;
    }
    $('vqChannels').onchange = syncForm;
    form.elements.auto_title.onchange = syncForm;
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
        edit = null; form.reset(); $('vqChannels').value=''; syncForm(); $('vqReset').hidden = true;
        form.querySelector('[type=submit]').textContent='Add to queue';
    }
    $('vqReset').onclick=reset;
    function render(data) {
        status.textContent=data.worker_online?'Worker online':'Worker offline — jobs remain queued';
        const published = new Set(data.jobs.filter(j=>j.state==='published').map(j=>j.id));
        if (knownPublished === null || [...published].some(id=>!knownPublished.has(id))) {
            if (typeof refreshLiveVideoCatalog === 'function') void refreshLiveVideoCatalog();
        }
        knownPublished = published;
        const list=$('vqList'); list.replaceChildren();
        for (const j of data.jobs.slice().reverse()) {
            const row=document.createElement('div');
            row.style.cssText='border:1px solid rgba(128,128,128,.35);padding:8px;border-radius:8px;overflow-wrap:anywhere';
            const title=document.createElement('strong'); title.textContent=j.title || 'Original YouTube title (resolved by worker)';
            const detail=document.createElement('div');
            detail.textContent=j.channel+'/'+j.video_id+' · '+j.quality+'p max · '+j.state+' / '+j.stage+' '+j.detail;
            row.append(title,detail);
            function button(label,fn) {
                const b=document.createElement('button');b.type='button';b.textContent=label;
                b.onclick=async()=>{try{await fn();}catch(e){status.textContent=e.message;}};
                row.append(b);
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
                    $('vqReset').hidden=false;form.querySelector('[type=submit]').textContent='Save changes';
                });
                button('Cancel',async()=>{if(confirm('Cancel queued video?')){await api('/jobs/'+j.id+'/cancel','POST',{});await refresh();}});
            }
            if(j.state==='failed') button('Retry',async()=>{await api('/jobs/'+j.id+'/retry','POST',{});await refresh();});
            list.append(row);
        }
    }
    async function refresh() {
        if (busy || !allowed()) return;
        busy=true;
        try{channels();render(await api('/jobs'));}catch(e){status.textContent=e.message;}
        finally{busy=false;}
    }
    $('vqRefresh').onclick=refresh;
    form.onsubmit=async e=>{
        e.preventDefault();
        if(busy) return;
        busy=true;
        try{
            const data=Object.fromEntries(new FormData(form));
            data.auto_title=form.elements.auto_title.checked;
            data.channel=$('vqChannels').value;
            data.subtitles=form.elements.subtitles.checked;data.quality=Number(data.quality);
            if(edit && data.url===edit.url && (data.channel===edit.channel ||
                (!data.channel && data.channel_name===edit.channel_name))) data.video_id=edit.video_id;
            render(await api(edit===null?'/jobs':'/jobs/'+edit.id,edit===null?'POST':'PATCH',data));
            reset();
        }catch(e){status.textContent=e.message;}finally{busy=false;}
    };
    setInterval(()=>{
        const modal=document.getElementById('adminModal');
        if(!allowed()){section.hidden=true;section.style.display='none';$('vqList').replaceChildren();if(lastAuth){reset();lastAuth='';knownPublished=null;}return;}
        section.hidden=false;section.style.display='grid';lastAuth='admin';
        if(!modal.classList.contains('hidden') && !document.hidden) refresh();
    },10000);
    section.hidden=!allowed();section.style.display=allowed()?'grid':'none';
    syncForm();
    document.getElementById('navAdminPanel')?.addEventListener('click',()=>{section.hidden=!allowed();section.style.display=allowed()?'grid':'none';channels();refresh();});
})();
