const SHELL_CACHE='consensus-radar-shell-v6';
const DATA_CACHE='consensus-radar-data-v2';
const LEGACY_DATA_CACHE='consensus-radar-data-v1';
const SCOPE_URL=new URL(self.registration.scope);
const DATA_KEY=new URL('data.json',SCOPE_URL).href;
const SHELL_FILES=['./','./index.html','./manifest.webmanifest','./watchlist.js','./assets/06-cr-app-icon.svg','./assets/06-cr-app-icon.png','./assets/06-cr-mark.svg','./assets/cr-logo-full.svg','./assets/06-cr-icon-192.png','./assets/06-cr-icon-512.png','./assets/06-cr-maskable-512.png','./assets/06-apple-touch-icon.png','./assets/06-favicon.svg','./assets/06-favicon.ico','./assets/brand-prstk.png','./assets/brand-dinv.png'];
async function validData(response){
  try{const text=await response.clone().text();const parsed=JSON.parse(text);return Array.isArray(parsed.cards)?text:null}catch(_){return null}
}
async function seedDataCache(){
  const current=await caches.open(DATA_CACHE);
  try{
    const previous=await caches.open(LEGACY_DATA_CACHE).then(cache=>cache.match(DATA_KEY));
    if(previous&&!await current.match(DATA_KEY)){
      const text=await validData(previous);
      if(text)await current.put(DATA_KEY,new Response(text,{status:200,headers:{'Content-Type':'application/json; charset=utf-8'}}));
    }
  }catch(_){}
  try{
    const response=await fetch(DATA_KEY,{cache:'no-store'});
    if(!response.ok)throw new Error('data unavailable');
    const text=await validData(response);
    if(!text)throw new Error('invalid data');
    await current.put(DATA_KEY,new Response(text,{status:200,headers:{'Content-Type':'application/json; charset=utf-8'}}));
  }catch(_){}
}
self.addEventListener('install',event=>{event.waitUntil(Promise.all([caches.open(SHELL_CACHE).then(cache=>cache.addAll(SHELL_FILES)).catch(()=>{}),seedDataCache()]).then(()=>self.skipWaiting()))});
self.addEventListener('activate',event=>{event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(key=>key.startsWith('consensus-radar-')&&![SHELL_CACHE,DATA_CACHE].includes(key)).map(key=>caches.delete(key)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',event=>{
  const request=event.request;if(request.method!=='GET')return;
  const url=new URL(request.url);if(url.origin!==self.location.origin)return;
  if(url.href.split('?')[0]===DATA_KEY){
    event.respondWith(fetch(request,{cache:'no-store'}).then(async response=>{
      if(!response.ok)throw new Error('data request failed');
      const text=await validData(response);if(!text)throw new Error('invalid data schema');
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
  const pathname=url.pathname;
  const isShellFile=pathname.startsWith(SCOPE_URL.pathname)&&(pathname.endsWith('/manifest.webmanifest')||pathname.endsWith('/watchlist.js')||pathname.includes('/assets/'));
  if(isShellFile){
    event.respondWith(caches.open(SHELL_CACHE).then(async cache=>{
      const cached=await cache.match(request);
      if(cached)return cached;
      const response=await fetch(request);
      if(response.ok)await cache.put(request,response.clone());
      return response;
    }));
  }
});