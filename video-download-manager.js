/* Verified-admin video queue; no storage keys in browser. */
(() => {
    const host = document.querySelector('#adminModal .modal-content');
    if (!host) return;
    const section = document.createElement('section');
    section.className = 'admin-cover-tools';
    section.style.cssText = 'display:grid;gap:8px;margin:16px 0;min-width:0';
    section.innerHTML = '<h3>Download Manager</h3><small>Queue authorized video downloads for your workstation (720p maximum, no video encoding).</small>'+
      '<label>Queue API HTTPS URL<input id="vqEndpoint" type="url" placeholder="https://queue.example.com"></label>'+
      '<form id="vqForm" style="display:grid;gap:8px">'+
      '<label>YouTube URL<input name="url" type="url" required></label>'+
      '<label>Video title<input name="title" required maxlength="300"></label>'+
      '<label>Existing channel<select id="vqChannels"><option value="">New / custom channel</option></select></label>'+
      '<label>Channel ID<input name="channel" required pattern="[a-z0-9][a-z0-9_-]{0,79}"></label>'+
      '<label>New channel name<input name="channel_name" maxlength="150"></label>'+
      '<label>Video ID<input name="video_id" required pattern="[a-z0-9][a-z0-9_-]{0,79}"></label>'+
      '<label>Maximum resolution<select name="quality"><option value="720">720p</option><option value="480">480p</option><option value="360">360p</option></select></label>'+
      '<label><input name="subtitles" type="checkbox" checked> Download available subtitles</label>'+
      '<label>Subtitle languages<input name="languages" value="en" placeholder="en,ja"></label>'+
      '<button type="submit">Add to queue</button><button type="button" id="vqReset" hidden>Discard edit</button></form>'+
      '<button id="vqRefresh" type="button">Refresh queue</button><small id="vqStatus" aria-live="polite"></small>'+
      '<div id="vqList" style="display:grid;gap:8px;max-height:380px;overflow:auto"></div>';
    host.insertBefore(section,host.querySelector('.modal-actions'));
    const $ = id => section.querySelector('#'+id);
    const form = $('vqForm'), endpoint = $('vqEndpoint'), status = $('vqStatus');
    endpoint.value = localStorage.getItem('w41it-video-queue-endpoint') || '';
    let edit = null, busy = false, lastAuth = '';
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
    }
    $('vqChannels').onchange = e => { form.elements.channel.value=e.target.value; };
    function base() {
        const url = new URL(endpoint.value.trim());
        if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash)
            throw new Error('Use an HTTPS queue API URL');
        return url.href.replace(/\/+$/,'');
    }
    async function api(path,method='GET',data) {
        if (!allowed()) throw new Error('Verified administrator required');
        const target = base();
        // Never send the admin JWT to a new host without explicit confirmation.
        if (localStorage.getItem('w41it-video-queue-endpoint') !== target) {
            if (!confirm('Trust this queue server with a short-lived Appwrite admin JWT?\n'+target))
                throw new Error('Queue endpoint not approved');
            localStorage.setItem('w41it-video-queue-endpoint',target);
        }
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
        edit = null; form.reset(); $('vqReset').hidden = true;
        form.querySelector('[type=submit]').textContent='Add to queue';
    }
    $('vqReset').onclick=reset;
    function render(data) {
        status.textContent=data.worker_online?'Worker online':'Worker offline — jobs remain queued';
        const list=$('vqList'); list.replaceChildren();
        for (const j of data.jobs.slice().reverse()) {
            const row=document.createElement('div');
            row.style.cssText='border:1px solid rgba(128,128,128,.35);padding:8px;border-radius:8px;overflow-wrap:anywhere';
            const title=document.createElement('strong'); title.textContent=j.title;
            const detail=document.createElement('div');
            detail.textContent=j.channel+'/'+j.video_id+' · '+j.quality+'p max · '+j.state+' / '+j.stage+' '+j.detail;
            row.append(title,detail);
            function button(label,fn) {
                const b=document.createElement('button');b.type='button';b.textContent=label;
                b.onclick=async()=>{try{await fn();}catch(e){status.textContent=e.message;}};
                row.append(b);
            }
            if (j.state==='queued') {
                button('Edit',()=>{edit=j.id;for(const key of ['url','title','channel','channel_name','video_id','quality','languages'])
                    form.elements[key].value=j[key];form.elements.subtitles.checked=j.subtitles;
                    $('vqReset').hidden=false;form.querySelector('[type=submit]').textContent='Save changes';});
                button('Cancel',async()=>{if(confirm('Cancel queued video?')){await api('/jobs/'+j.id+'/cancel','POST',{});await refresh();}});
            }
            if(j.state==='failed') button('Retry',async()=>{await api('/jobs/'+j.id+'/retry','POST',{});await refresh();});
            list.append(row);
        }
    }
    async function refresh() {
        if (busy || !allowed() || !endpoint.value.trim()) return;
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
            data.subtitles=form.elements.subtitles.checked;data.quality=Number(data.quality);
            render(await api(edit===null?'/jobs':'/jobs/'+edit,edit===null?'POST':'PATCH',data));
            reset();
        }catch(e){status.textContent=e.message;}finally{busy=false;}
    };
    setInterval(()=>{
        const modal=document.getElementById('adminModal');
        if(!allowed()){section.hidden=true;section.style.display='none';$('vqList').replaceChildren();if(lastAuth){reset();lastAuth='';}return;}
        section.hidden=false;section.style.display='grid';lastAuth='admin';
        if(!modal.classList.contains('hidden') && endpoint.value.trim() &&
           localStorage.getItem('w41it-video-queue-endpoint')===endpoint.value.trim().replace(/\/+$/,'')) refresh();
    },10000);
    section.hidden=!allowed();section.style.display=allowed()?'grid':'none';
    document.getElementById('navAdminPanel')?.addEventListener('click',()=>{section.hidden=!allowed();section.style.display=allowed()?'grid':'none';channels();if(endpoint.value && localStorage.getItem('w41it-video-queue-endpoint')===endpoint.value.trim().replace(/\/+$/,''))refresh();});
})();
