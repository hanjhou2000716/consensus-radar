const SHELL_CACHE='consensus-radar-shell-v1';
const DATA_CACHE='consensus-radar-data-v1';
const SCOPE_URL=new URL(self.registration.scope);
const DATA_KEY=new URL('data.json',SCOPE_URL).href;
const SHELL_FILES=['./','./index.html','./manifest.webmanifest','./assets/cr-app-icon.svg','./assets/cr-app-icon.png','./assets/cr-mark.svg','./assets/brand-prstk.png','./assets/brand-dinv.png'];
self.addEventListener('install',event=>{event.waitUntil(Promise.all([caches.open(SHELL_CACHE).then(cache=>cache.addAll(SHELL_FILES)).catch(()=>{}),fetch(DATA_KEY,{cache:'no-store'}).then(async response=>{if(!response.ok)throw new Error('data unavailable');const text=await response.clone().text();const parsed=JSON.parse(text);if(!Array.isArray(parsed.cards))throw new Error('invalid data');await caches.open(DATA_CACHE).then(cache=>cache.put(DATA_KEY,new Response(text,{status:200,headers:{'Content-Type':'application/json; charset=utf-8'}})))}).catch(()=>{})]).then(()=>self.skipWaiting()))});
self.addEventListener('activate',event=>{event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(key=>key.startsWith('consensus-radar-')&&![SHELL_CACHE,DATA_CACHE].includes(key)).map(key=>caches.delete(key)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',event=>{
  const request=event.request;if(request.method!=='GET')return;
  const url=new URL(request.url);if(url.origin!==self.location.origin)return;
  if(url.href.split('?')[0]===DATA_KEY){
    event.respondWith(fetch(request,{cache:'no-store'}).then(async response=>{
      if(!response.ok)throw new Error('data request failed');
      const text=await response.clone().text();let parsed;
      try{parsed=JSON.parse(text)}catch(e){throw new Error('invalid data')}
      if(!parsed||!Array.isArray(parsed.cards))throw new Error('invalid data schema');
      const headers=new Headers(response.headers);headers.set('Content-Type','application/json; charset=utf-8');
      await caches.open(DATA_CACHE).then(cache=>cache.put(DATA_KEY,new Response(text,{status:200,headers})));
      return response;
    }).catch(async()=>await caches.open(DATA_CACHE).then(cache=>cache.match(DATA_KEY))||new Response(JSON.stringify({error:'offline-data-unavailable'}),{status:503,headers:{'Content-Type':'application/json'}})));
    return;
  }
  if(request.mode==='navigate'){
    event.respondWith(fetch(request).then(async response=>{if(response.ok)await caches.open(SHELL_CACHE).then(cache=>cache.put('./index.html',response.clone()));return response}).catch(async()=>{const shell=await caches.open(SHELL_CACHE);return await shell.match(request)||await shell.match(SCOPE_URL.href)||await shell.match(new URL('index.html',SCOPE_URL).href)||new Response('目前離線，尚無可用的頁面快取。',{status:503,headers:{'Content-Type':'text/plain; charset=utf-8'}})}));
    return;
  }
  if(url.pathname.startsWith(SCOPE_URL.pathname)&&(url.pathname.endsWith('/manifest.webmanifest')||url.pathname.includes('/assets/'))){
    event.respondWith(caches.match(request).then(cached=>cached||fetch(request).then(async response=>{if(response.ok)await caches.open(SHELL_CACHE).then(cache=>cache.put(request,response.clone()));return response})));
  }
});