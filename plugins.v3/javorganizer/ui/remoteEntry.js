// Built by tools/javorganizer-ui/build.cjs
let shared, components
export function init(scope) { shared = scope }
export async function get(name) {
  const key = name.replace(/^\.\//,'')
  if (!['Page','Config'].includes(key)) throw Error('Unknown component')
  if (!components) {
    const provider = Object.values(shared.vue)[0]
    const factory = await provider.get()
    components = create(await factory())
  }
  return () => components[key]
}

function create(Vue) {
  const {ref, computed, reactive, onMounted, onUnmounted, watch, h, resolveComponent} = Vue
  const Style = () => h('style', null, ".jo {\n  --ink:rgb(var(--v-theme-on-surface,30,43,63)); --paper:rgb(var(--v-theme-surface,255,255,255));\n  --line:rgba(var(--v-theme-on-surface,30,43,63),.13); --muted:rgba(var(--v-theme-on-surface,30,43,63),.66);\n  --wash:rgba(var(--v-theme-on-surface,30,43,63),.04); --tint:rgba(39,163,143,.10);\n  --brand:#158d80; --jade:color-mix(in srgb,#14ad95 65%,var(--ink));\n  position:relative; background:var(--paper); color:var(--ink); font-size:14px; line-height:1.55;\n  display:flex;flex-direction:column;width:100%;max-height:88vh;max-height:88dvh;overflow:hidden;\n  container:organizer / inline-size; border-radius:16px; text-align:start;\n}\n.jo * {box-sizing:border-box}\n.jo :is(footer,.jo-title,.jo-actions,.jo-tools,.jo-query,.jo-name,.jo-segment,nav,.jo-line,.jo-signals,.jo-meta,.jo-config-tools,.jo-find) {\n  display:flex; align-items:center; gap:8px;min-width:0\n}\n.jo .jo-main {overflow:auto;overscroll-behavior:contain;padding:14px 24px 18px;min-height:0}\n.jo header {display:grid;align-items:center;gap:8px;grid-template-columns:minmax(0,1fr) auto auto;padding:15px 15px 15px 24px;border-bottom:1px solid var(--line);flex:none}\n.jo .jo-title {font-size:19px;font-weight:700;letter-spacing:.35px;gap:12px}\n.jo .jo-logo {width:42px;height:42px;flex:none}\n.jo small {display:block;font-size:13px;font-weight:400;color:var(--muted);overflow-wrap:anywhere}\n.jo .jo-title small {font-size:11px;letter-spacing:.4px;font-weight:500}\n.jo .jo-actions,.jo .jo-tools,.jo nav {flex-wrap:wrap}\n.jo .jo-actions {justify-content:flex-end;gap:7px}\n.jo :where(button):not(:where(.jo-form *)) {\n  display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:36px;padding:8px 12px;\n  font:inherit;font-size:13px;line-height:1.4;font-weight:600;border:1px solid var(--line);border-radius:9px;\n  color:inherit;background:var(--paper);cursor:pointer;transition:background-color .16s,border-color .16s;\n}\n.jo button:disabled {cursor:default;opacity:.5}\n.jo :where(button):not(:where(.jo-form *)):not(:disabled):hover {border-color:var(--brand);background:var(--tint)}\n.jo :focus-visible {outline:2px solid #38b5a9;outline-offset:2px}\n.jo .jo-icon {width:17px;height:17px;flex:none}\n.jo .jo-link {background:var(--tint);color:var(--jade);border-color:transparent}\n.jo button.jo-primary {background:#097b70;color:white;border-color:transparent}\n.jo button.jo-primary:hover:not(:disabled) {background:#08655d}\n.jo .jo-close {width:42px;height:42px;border:0;padding:0;border-radius:50%;background:transparent}\n.jo .jo-close .jo-icon {width:23px;height:23px}\n.jo .jo-danger {color:color-mix(in srgb,#e84951 76%,var(--ink));background:#ed424b10;border-color:#ed424b40}\n.jo button.jo-danger:not(:disabled):hover {background:#bd2839;color:white;border-color:transparent}\n.jo .jo-signals {flex-wrap:wrap;gap:5px 19px;margin:0 0 14px;font-size:13px}\n.jo .jo-signals span:before {content:\"\";display:inline-block;width:8px;height:8px;margin-right:7px;border-radius:50%;background:#e39b46}\n.jo .jo-signals .on:before {background:#22b092}\n.jo .jo-signals small {margin-left:auto;font-variant-numeric:tabular-nums}\n.jo .jo-overview {display:flex;align-items:center;padding:12px 18px 12px 12px;min-height:144px;gap:8px;border-radius:17px;color:#fff;background:linear-gradient(108deg,#122739,#124852)}\n.jo .jo-strip {width:20%;max-width:197px;flex:none}\n.jo .jo-cards {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));flex:1;min-width:0}\n.jo .jo-cards button {position:relative;display:grid;justify-content:stretch;gap:3px;border:0;background:transparent;text-align:left;padding:12px 2.15cqw;color:white;font-weight:500}\n.jo .jo-cards button+button:before {content:\"\";position:absolute;left:0;top:18%;height:64%;border-left:1px solid #bde9e82b}\n.jo .jo-cards button:hover:not(:disabled) {background:#a9fff112}\n.jo .jo-cards span {display:flex;align-items:center;gap:7px;color:#e0f0f3;font-size:14px}\n.jo .jo-cards .jo-icon {color:#83dccc}\n.jo .jo-cards b {font-size:30px;font-variant-numeric:tabular-nums;color:#fff;font-weight:650}\n.jo .jo-cards .ok b {color:#74e7c6}\n.jo .jo-cards small {font-size:12px;color:#b3d1d9}\n.jo .jo-task {display:grid;align-items:center;grid-template-columns:auto 1fr auto;gap:20px;padding:16px 0;border-bottom:1px solid var(--line)}\n.jo progress {display:block;appearance:none;width:100%;height:6px;border:none;border-radius:8px;overflow:hidden;accent-color:#36c6ab;background:#789fab38;margin:8px 0 0}\n.jo progress::-webkit-progress-bar {background:transparent}\n.jo progress::-webkit-progress-value {background:#27b69d}\n.jo em,.jo .jo-count {display:inline-block;padding:2px 7px;border-radius:6px;font-style:normal;font-size:12px;background:var(--wash);white-space:nowrap}\n.jo .jo-count {padding:1px 6px;font-variant-numeric:tabular-nums}\n.jo :is(em.ok,.jo-tile,.jo-count) {background:var(--tint);color:var(--jade)}\n.jo :is(em.warn,.jo-tile.warn,.jo-note.warn,p.warn) {background:#ea9b3422;color:color-mix(in srgb,#e08a0a 63%,var(--ink))}\n.jo .jo-note,.jo .jo-body aside {border-radius:9px;padding:10px 14px;background:var(--tint);overflow-wrap:anywhere}\n.jo .jo-note {margin:10px 0}\n.jo .jo-work span {display:block}\n.jo .jo-work span+span {margin-top:10px}\n.jo nav {gap:5px;border-bottom:1px solid var(--line);padding:15px 0 12px}\n.jo nav button,.jo .jo-menu button {border-color:transparent;background:transparent;white-space:nowrap}\n.jo nav button.active,.jo .jo-menu button.active {box-shadow:inset 0 -2px var(--brand);background:var(--tint)}\n.jo .jo-tools,.jo footer,.jo .jo-config-tools {justify-content:space-between;padding:13px 0}\n.jo .jo-query {flex:1;max-width:460px;min-width:min(300px,100%)}\n.jo .jo-query :is(input,select),.jo .jo-body input,.jo .jo-find {\n  font:inherit;font-size:13px;padding:8px 11px;line-height:1.5;border-radius:9px;border:1px solid var(--line);background:var(--paper);color:var(--ink);appearance:auto;min-width:0\n}\n.jo .jo-query input,.jo .jo-find input {flex:1;min-width:0}\n.jo .jo-body input {display:block;width:100%;margin-top:9px}\n.jo input[type=checkbox]:not(.jo-form *) {width:17px;height:17px;flex:none;appearance:auto;accent-color:var(--brand);cursor:pointer;margin:0}\n.jo .jo-empty {padding:45px 10px;text-align:center;color:var(--muted)}\n.jo .jo-row,.jo .jo-result {padding:14px 3px;border-top:1px solid var(--line);overflow-wrap:anywhere}\n.jo .jo-row {display:grid;grid-template-columns:17px 52px minmax(0,1fr) minmax(127px,19%) 144px;gap:16px;align-items:center}\n.jo .jo-row:hover {background:var(--wash)}\n.jo .jo-row.selected {background:var(--tint)}\n.jo .jo-tile {width:48px;height:48px;display:grid;place-items:center;border-radius:13px}\n.jo .jo-tile .jo-icon {width:22px;height:22px}\n.jo .jo-service {grid-template-columns:45px 15% 12% minmax(0,1fr) auto}\n.jo .jo-service .jo-tile {width:38px;height:38px}\n.jo .jo-name {flex-direction:column;align-items:stretch;gap:3px}\n.jo .jo-name :is(strong,small,.jo-caption),.jo .jo-gallery :is(strong,small),.jo .jo-tag {display:block;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}\n.jo .jo-name strong {font-size:15px;min-width:0;font-weight:650}\n.jo .jo-tag {font-size:12px;color:var(--muted);max-width:40%}\n.jo .jo-meta {font-size:13px;color:var(--muted)}\n.jo .jo-meta.missing {color:color-mix(in srgb,#dd920a 60%,var(--ink))}\n.jo .jo-meta .jo-icon {width:15px;height:15px}\n.jo .jo-cover,.jo .jo-art,.jo .jo-detail-cover {position:relative;aspect-ratio:2/3;border-radius:7px;overflow:hidden;background:linear-gradient(135deg,#1e3445,#236663);color:white;display:grid;place-items:center;padding:0;border:none}\n.jo .jo-cover {width:52px}\n.jo .jo-detail-cover {float:right;margin:0 0 12px 16px;width:90px}\n.jo :is(.jo-cover,.jo-art,.jo-detail-cover) .jo-picture {position:absolute;inset:0;display:grid;place-items:center;font-size:10px;text-align:center}\n.jo .jo-picture img {display:block;width:100%;height:100%;object-fit:cover}\n.jo .jo-fallback {overflow-wrap:anywhere;max-width:100%;padding:4px}\n.jo .jo-gallery {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:20px 16px;padding:4px 0 18px}\n.jo .jo-gallery>div {position:relative;min-width:0}\n.jo .jo-gallery input {position:absolute;left:9px;top:9px}\n.jo .jo-gallery button {display:block;width:100%;padding:0;text-align:left;border:0}\n.jo .jo-gallery :is(strong,small) {padding-inline:3px}\n.jo .jo-art {border-radius:10px;margin-bottom:8px}\n.jo .jo-art em {position:absolute;bottom:7px;left:7px;background:#101c28d9;color:white;max-width:90%;overflow:hidden;text-overflow:ellipsis}\n.jo footer {flex:none;border-top:1px solid var(--line);padding-bottom:0}\n.jo .jo-shade {position:absolute;inset:0;z-index:10;display:grid;place-items:center;grid-template-columns:minmax(0,1fr);grid-template-rows:minmax(0,1fr);padding:14px;background:#0b1e3180}\n.jo .jo-modal {border-radius:16px;width:min(510px,100%);max-height:100%;overflow:auto;background:var(--paper);box-shadow:0 18px 48px #07142933;overflow-wrap:anywhere}\n.jo .jo-modal .jo-tools {border-bottom:1px solid var(--line);padding:10px 12px 10px 20px;font-size:16px}\n.jo .jo-body {padding:20px}\n.jo .jo-body :is(aside,p,label) {display:block;margin:0 0 15px}\n.jo .jo-body aside {clear:both;background:var(--wash)}\n.jo .jo-config-tools {padding:2px 0 12px;flex-wrap:wrap}\n.jo .jo-find {flex:1;max-width:365px;color:var(--muted)}\n.jo .jo-find input {font:inherit;border:none;background:none;outline:0;color:var(--ink)}\n.jo .jo-find:focus-within {border-color:var(--brand)}\n.jo .jo-hits button {width:100%;justify-content:space-between;text-align:left;padding:12px;flex-wrap:wrap;border:none;border-bottom:1px solid var(--line)}\n.jo .jo-menu {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));padding:0 0 13px;gap:5px;border-bottom:1px solid var(--line)}\n.jo .jo-menu button {padding:10px 0;gap:8px}\n.jo .jo-menu button.active .jo-icon {color:var(--jade)}\n.jo .jo-fields nav {padding:12px 0 0;border:0}\n.jo .jo-fields nav button {font-size:12px;padding:5px 10px;min-height:31px}\n.jo .jo-fields nav button.active {box-shadow:none;color:var(--jade)}\n.jo .jo-fields .jo-tools {padding:14px 0 0}\n.jo .jo-form {--v-theme-primary:21,141,128;padding:20px 0 12px;overflow-wrap:anywhere}\n.jo .jo-form .jo-highlight {outline:2px solid #24b99f;outline-offset:4px;border-radius:8px}\n.jo .jo-form img {max-width:100%;height:auto;display:block;margin:auto}\n.jo .jo-form .jo-picture {display:block;min-height:32px}\n.jo .jo-form .v-alert__content {white-space:pre-line}\n.jo .jo-form .v-input {min-width:0}\n.jo .jo-form>.v-row {margin-inline:0}\n.jo .jo-form>.v-row>[class*=\"v-col\"] {padding-inline:8px}\n.jo .jo-segment {gap:2px;background:var(--wash);padding:3px;border-radius:9px}\n.jo .jo-segment button {border:0;background:transparent}\n.jo .jo-segment button.active {background:var(--paper);box-shadow:0 1px 5px #13223822;color:var(--jade)}\n.jo.jo-config footer {padding:13px 24px}\n.jo.jo-config footer .jo-primary {margin-left:auto}\n@container organizer (max-width:920px) {\n .jo .jo-strip {display:none}\n .jo .jo-cards button {padding-inline:3cqw}\n .jo .jo-row {gap:11px}\n .jo .jo-gallery {grid-template-columns:repeat(4,minmax(0,1fr))}\n}\n@container organizer (max-width:760px) {\n .jo .jo-task {grid-template-columns:1fr auto;gap:9px}\n .jo .jo-task div:nth-child(2) {grid-area:2/1/3/3}\n .jo .jo-main {padding:12px 14px 18px}\n .jo header {padding:12px 7px 12px 14px;gap:5px}\n .jo .jo-title {font-size:16px;gap:8px}\n .jo .jo-logo {width:34px;height:34px}\n .jo .jo-close {width:36px;height:36px}\n .jo .jo-actions {gap:5px}\n .jo button:not(:where(.jo-form *,.jo-gallery *,.jo-cards *,.jo-cover,.jo-close)) {padding:7px 9px}\n .jo .jo-menu {grid-template-columns:repeat(3,minmax(0,1fr));gap:3px}\n .jo .jo-query {max-width:none}\n .jo .jo-tools {gap:9px}\n .jo .jo-row {grid-template-columns:16px 46px minmax(0,1fr) auto;gap:5px 10px;padding:12px 0}\n .jo article .jo-actions {grid-area:2/4}\n .jo .jo-name {grid-column:3/5}\n .jo article>:nth-child(-n+2) {grid-row:1/3}\n .jo .jo-meta {grid-area:2/3;align-self:center;max-width:none;font-size:12px}\n .jo .jo-meta .jo-icon {display:none}\n .jo .jo-service {grid-template-columns:auto minmax(0,1fr) auto}\n .jo .jo-service span:nth-child(4) {grid-column:1/3;font-size:12px}\n .jo .jo-service .jo-actions {grid-area:2/3}\n .jo .jo-tile {width:42px;height:42px}\n .jo .jo-cover {width:46px}\n .jo .jo-config-tools small {display:none}\n .jo .jo-find {max-width:none}\n .jo.jo-config footer {padding:10px 14px}\n}\n@container organizer (max-width:570px) {\n .jo .jo-full,.jo .jo-tag,.jo .jo-cards small {display:none}\n .jo .jo-signals {font-size:12px;gap:5px 10px;margin-bottom:10px}\n .jo .jo-signals small {font-size:11px}\n .jo .jo-overview {padding:8px 0;min-height:94px;border-radius:13px}\n .jo .jo-cards span {font-size:12px;justify-content:center}\n .jo .jo-cards .jo-icon {display:none}\n .jo .jo-cards button {padding:8px 0;text-align:center;gap:6px}\n .jo .jo-cards b {font-size:22px}\n .jo .jo-task {display:flex;flex-direction:column;align-items:stretch}\n .jo nav {gap:2px;justify-content:space-between;padding:11px 0}\n .jo nav button:not(.jo-form *) {font-size:12px;gap:3px;padding:8px 5px}\n .jo .jo-count {font-size:11px;padding:1px 4px}\n .jo .jo-query {flex-basis:100%}\n .jo .jo-gallery {grid-template-columns:repeat(3,minmax(0,1fr));gap:15px 10px}\n .jo .jo-menu button {gap:4px;font-size:12px}\n .jo .jo-name small,.jo footer small {font-size:11px}\n .jo .jo-name strong {font-size:14px}\n .jo .jo-body {padding:14px}\n .jo .jo-line {gap:5px}\n .jo footer {flex-wrap:wrap}\n .jo .jo-row {gap:7px}\n .jo .jo-name {grid-column:3/5}\n .jo article .jo-meta {grid-area:2/3;max-width:none;min-width:0;font-size:11px}\n .jo article .jo-actions {grid-area:2/4;justify-content:end}\n .jo article .jo-actions button {min-height:32px;font-size:12px;padding:6px 8px}\n}\n@container organizer (max-width:400px) {\n .jo .jo-gallery {grid-template-columns:repeat(2,minmax(0,1fr))}\n .jo .jo-signals small,.jo .jo-menu .jo-icon {display:none}\n .jo .jo-title {font-size:15px;gap:6px}\n .jo .jo-logo {width:30px;height:30px}\n .jo .jo-name .jo-line {flex-wrap:wrap}\n .jo .jo-menu button {padding-inline:2px}\n .jo .jo-count {display:none}\n .jo .jo-signals {gap:14px}\n .jo .jo-title small {font-size:10px;letter-spacing:0}\n}\n@container organizer (max-width:345px) {\n .jo article .jo-actions {grid-area:3/3/4/5}\n .jo article .jo-meta {grid-area:2/3/3/5}\n .jo .jo-title {font-size:14px}\n .jo .jo-logo {width:25px;height:25px}\n .jo .jo-cards span {font-size:11px}\n .jo nav button:not(.jo-form *) {padding-inline:3px}\n}\n\n.jo .jo-upgrades,.jo .jo-map{overflow-wrap:anywhere;padding:12px;line-height:1.65}\n.jo .jo-upgrades>div{padding:10px 0;border-bottom:1px solid #80999744}\n.jo .jo-pair{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr) auto;gap:10px;margin:12px 0}\n.jo .jo-map p,.jo .jo-upgrades p{margin:4px 0;font-size:13px}\n.jo nav{flex-wrap:wrap}\n@media(max-width:580px){.jo .jo-pair{grid-template-columns:minmax(0,1fr) auto}.jo .jo-pair>:nth-child(2){grid-row:2}.jo .jo-pair>button{grid-area:1/2/3/3}}\n")
  // Inline strokes also work when MoviePilot has no MDI webfont installed.
  const paths = {
    edit:'M14 5l5 5M4 20l5-1 12-12-5-5L4 14z',
    clock:'M12 7v6l3 2M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
    search:'M21 21l-5-5M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0',
    close:'M5 5l14 14M19 5L5 19',
    refresh:'M20 5v6h-6M20 11a8 8 0 1 0-2 7',
    film:'M3 4h18v16H3zM7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4M10 12l2 2 3-4',
    pending:'M8 5H5v16h14V5h-3M9 3h6v4H9zM12 11v3M12 17v.1',
    folder:'M21 10V7H11L9 4H3v15h7M19 15a4 4 0 1 1-8 0 4 4 0 1 1 8 0M18 18l4 4',
    pulse:'M2 12h5l3-9 4 18 3-9h5',
    tune:'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4v4M17 10v4M6 16v4',
    ingest:'M3 5h6l2 2h10v13H3zM8 14h8m-3-3 3 3-3 3',
    translate:'M3 6h12M9 3v3M5 9l7 8M13 6Q11 15 3 18M13 21l4-10 4 10M15 18h4',
    artwork:'M3 4h18v16H3zM3 17l6-6 4 4 3-3 5 5M16 8h.1',
    calendar:'M3 5h18v16H3zM7 3v4M17 3v4M3 10h18M8 15l3 3 5-5',
    tools:'M14 4a5 5 0 0 0-5 7l-6 6 4 4 6-6a6 6 0 0 0 7-7l-4 4-4-4 4-4z',
    grid:'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
    list:'M3 6h1m4 0h13M3 12h1m4 0h13M3 18h1m4 0h13'
  }
  const Glyph = ({name})=>h('svg',{class:'jo-icon',viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    'stroke-width':name==='close'?2.2:1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'},[h('path',{d:paths[name]})])
  const props = ['api','pluginId','initialConfig','show_switch']
  const emits = ['layout','close','save','switch']
  const unwrap = x => x && typeof x.success === 'boolean' && 'data' in x && x.success ? x.data : x
  const root = 'plugin/JavOrganizer/'
  const short = s => (s||'').split('/').pop()
  function when(t) {
    if (t === -1) return '需人工处理'
    if (t === 0) return '下轮监控处理'
    if (!t || t*1000 <= Date.now()) return '已到重试时间'
    return new Date(t*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
  }
  function testTools(api) {
    const checking = ref(false), results = ref([])
    let stopped = false
    onUnmounted(()=>stopped=true)
    async function test(list) {
      if(checking.value) return
      checking.value=true
      results.value=[]
      try {
        for(const service of list) {
          if(stopped) break
          try {
            const res = unwrap(await api.post(root+'check',null,{params:{service},timeout:60000,feedback:'silent'}))
            results.value.push(res.result || '检测未返回结果')
          } catch { results.value.push(service+' 请求未完成') }
        }
      } finally { checking.value=false }
    }
    return {test,checking,results}
  }
  // Authenticated images never include a token in the URL.
  const Picture = {
    props:['api','url','alt'],
    setup(p) {
      const src=ref('')
      let seq=0,observer
      const holder=ref(null), visible=ref(false)
      onMounted(()=>{
        if(!window.IntersectionObserver){visible.value=true;return}
        observer=new IntersectionObserver(entries=>{if(entries.some(e=>e.isIntersecting)){visible.value=true;observer.disconnect()}},{rootMargin:'120px'})
        observer.observe(holder.value)
      })
      function clear(){seq++;if(src.value)URL.revokeObjectURL(src.value);src.value=''}
      watch([()=>p.url,visible],async ([url,show])=>{
        if(!show)return
        clear()
        const ticket=seq
        try {
          const blob=await p.api.get(url,{responseType:'blob',feedback:'silent'})
          if(ticket===seq && blob?.size && blob.type.startsWith('image/')) src.value=URL.createObjectURL(blob)
        } catch {}
      },{immediate:true})
      onUnmounted(()=>{observer?.disconnect();clear()})
      return ()=>h('span',{class:'jo-picture',ref:holder},[src.value ? h('img',{src:src.value,alt:p.alt,loading:'lazy'}) : h('span',{class:'jo-fallback'},p.alt)])
    }
  }

  const Page = {
    props,emits,components:{Style,Picture,Glyph},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, createElementVNode: _createElementVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, toDisplayString: _toDisplayString, createTextVNode: _createTextVNode, createCommentVNode: _createCommentVNode, normalizeClass: _normalizeClass, renderList: _renderList, Fragment: _Fragment, vModelText: _vModelText, withDirectives: _withDirectives, vModelSelect: _vModelSelect, createBlock: _createBlock, vModelCheckbox: _vModelCheckbox, withKeys: _withKeys, withModifiers: _withModifiers } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")
  const _component_Picture = _resolveComponent("Picture")

  return (_openBlock(), _createElementBlock("div", {
    class: "jo",
    onKeydown: _withKeys(_withModifiers($event => (!_ctx.submitting && (_ctx.modal=null)), ["stop"]), ["esc"])
  }, [
    _createVNode(_component_Style),
    _createElementVNode("header", {
      inert: !!_ctx.modal
    }, [
      _createElementVNode("div", { class: "jo-title" }, [
        (_openBlock(), _createElementBlock("svg", {
          xmlns: "http://www.w3.org/2000/svg",
          viewBox: "0 0 128 128",
          width: "512",
          height: "512",
          fill: "none",
          "aria-hidden": "true",
          class: "jo-logo"
        }, [
          _createElementVNode("defs", null, [
            _createElementVNode("linearGradient", {
              id: "jo-shell",
              x1: ".1",
              y1: ".05",
              x2: ".84",
              y2: "1"
            }, [
              _createElementVNode("stop", { "stop-color": "#217572" }),
              _createElementVNode("stop", {
                offset: ".53",
                "stop-color": "#123d4e"
              }),
              _createElementVNode("stop", {
                offset: "1",
                "stop-color": "#0d2236"
              })
            ]),
            _createElementVNode("linearGradient", {
              id: "jo-jade",
              x1: "0",
              y1: "0",
              x2: "1",
              y2: ".9"
            }, [
              _createElementVNode("stop", { "stop-color": "#9effdf" }),
              _createElementVNode("stop", {
                offset: "1",
                "stop-color": "#27c7ac"
              })
            ]),
            _createElementVNode("linearGradient", {
              id: "jo-ice",
              x1: ".2",
              y1: ".1",
              x2: ".7",
              y2: "1"
            }, [
              _createElementVNode("stop", { "stop-color": "#fff" }),
              _createElementVNode("stop", {
                offset: "1",
                "stop-color": "#d1f6ee"
              })
            ])
          ]),
          _createElementVNode("rect", {
            x: "1",
            y: "1",
            width: "126",
            height: "126",
            rx: "31",
            fill: "url(#jo-shell)"
          }),
          _createElementVNode("rect", {
            x: "2",
            y: "2",
            width: "124",
            height: "124",
            rx: "30",
            stroke: "#afffe5",
            "stroke-opacity": ".18",
            "stroke-width": "2"
          }),
          _createElementVNode("path", {
            d: "M21 55h86v37q0 13-13 13H34q-13 0-13-13Z",
            fill: "#081929",
            opacity: ".4",
            transform: "translate(0 4)"
          }),
          _createElementVNode("path", {
            d: "M21 55h86v37q0 13-13 13H34q-13 0-13-13Z",
            fill: "url(#jo-ice)"
          }),
          _createElementVNode("path", {
            d: "M55 69q0-4 4-2l19 11q4 2 0 4L59 93q-4 2-4-2Z",
            fill: "#135264"
          }),
          _createElementVNode("g", { transform: "translate(21 49) rotate(-13)" }, [
            _createElementVNode("path", {
              d: "M0 0v-8q0-9 9-9h67q9 0 9 9v8Z",
              fill: "url(#jo-jade)"
            }),
            _createElementVNode("path", {
              d: "M13-17h11L34 0H23Zm22 0h11L56 0H45Zm22 0h11L78 0H67Z",
              fill: "#143e4c"
            })
          ]),
          _createElementVNode("path", {
            d: "M0-13Q1-2 12 0Q1 2 0 13Q-2 2-12 0Q-2-2 0-13",
            fill: "#98ffdc",
            transform: "translate(97 47)"
          })
        ])),
        _createElementVNode("div", null, [
          _createTextVNode("番号刮削助手"),
          _createElementVNode("small", null, "MoviePilot　/　" + _toDisplayString(_ctx.data?.version||'2.4.0'), 1 /* TEXT */)
        ])
      ]),
      _createElementVNode("div", { class: "jo-actions" }, [
        _createElementVNode("button", {
          onClick: $event => (_ctx.refresh()),
          "aria-label": "刷新"
        }, [
          _createVNode(_component_Glyph, { name: "refresh" }),
          _createElementVNode("span", { class: "jo-full" }, "刷新")
        ], 8 /* PROPS */, ["onClick"]),
        (_ctx.show_switch!==false)
          ? (_openBlock(), _createElementBlock("button", {
              key: 0,
              onClick: $event => (_ctx.$emit('switch')),
              class: "jo-primary"
            }, "设置", 8 /* PROPS */, ["onClick"]))
          : _createCommentVNode("v-if", true)
      ]),
      _createElementVNode("button", {
        class: "jo-close",
        "aria-label": "关闭",
        title: "关闭",
        onClick: $event => (_ctx.$emit('close'))
      }, [
        _createVNode(_component_Glyph, { name: "close" })
      ], 8 /* PROPS */, ["onClick"])
    ], 8 /* PROPS */, ["inert"]),
    _createElementVNode("div", {
      class: "jo-main",
      inert: !!_ctx.modal
    }, [
      (_ctx.error)
        ? (_openBlock(), _createElementBlock("p", {
            key: 0,
            class: "jo-note warn",
            role: "alert"
          }, _toDisplayString(_ctx.error), 1 /* TEXT */))
        : _createCommentVNode("v-if", true),
      (!_ctx.data&&!_ctx.error)
        ? (_openBlock(), _createElementBlock("p", { key: 1 }, "正在读取运行状态…"))
        : _createCommentVNode("v-if", true),
      (_ctx.data)
        ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
            (!_ctx.data.enabled)
              ? (_openBlock(), _createElementBlock("p", {
                  key: 0,
                  class: "jo-note warn"
                }, "插件已关闭，维护任务暂停。"))
              : _createCommentVNode("v-if", true),
            _createElementVNode("div", { class: "jo-signals" }, [
              _createElementVNode("span", {
                class: _normalizeClass({on:_ctx.data.enabled})
              }, _toDisplayString(_ctx.data.enabled?'插件已开启':'插件已关闭'), 3 /* TEXT, CLASS */),
              _createElementVNode("span", {
                class: _normalizeClass({on:_ctx.data.enabled&&_ctx.data.monitor})
              }, "115 监控" + _toDisplayString(_ctx.data.enabled&&_ctx.data.monitor?'中':'关闭'), 3 /* TEXT, CLASS */),
              _createElementVNode("small", null, "上次更新　" + _toDisplayString(_ctx.updated), 1 /* TEXT */)
            ]),
            _createElementVNode("section", {
              class: "jo-overview",
              "aria-label": "入库概览"
            }, [
              _createElementVNode("div", { class: "jo-cards" }, [
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.cards, (c) => {
                  return (_openBlock(), _createElementBlock("button", {
                    key: c[0],
                    class: _normalizeClass(c[5]),
                    onClick: $event => (_ctx.go(c[3],c[4]))
                  }, [
                    _createElementVNode("span", null, [
                      _createVNode(_component_Glyph, {
                        name: c[6]
                      }, null, 8 /* PROPS */, ["name"]),
                      _createTextVNode(_toDisplayString(c[0]), 1 /* TEXT */)
                    ]),
                    _createElementVNode("b", null, _toDisplayString(typeof c[1]==='number'?c[1].toLocaleString('zh-CN'):c[1]), 1 /* TEXT */),
                    _createElementVNode("small", null, _toDisplayString(c[2]), 1 /* TEXT */)
                  ], 10 /* CLASS, PROPS */, ["onClick"]))
                }), 128 /* KEYED_FRAGMENT */))
              ]),
              (_openBlock(), _createElementBlock("svg", {
                class: "jo-strip",
                "aria-hidden": "true",
                viewBox: "0 0 224 140",
                fill: "none"
              }, [
                _createElementVNode("g", {
                  transform: "rotate(12 129 70)",
                  stroke: "#61d3bb",
                  "stroke-width": "1.6"
                }, [
                  _createElementVNode("rect", {
                    x: "81",
                    y: "24",
                    width: "118",
                    height: "84",
                    rx: "9",
                    fill: "#225e65"
                  }),
                  _createElementVNode("rect", {
                    x: "88",
                    y: "31",
                    width: "104",
                    height: "70",
                    rx: "5",
                    fill: "#154452"
                  })
                ]),
                _createElementVNode("g", { transform: "rotate(-10 101 76)" }, [
                  _createElementVNode("rect", {
                    x: "34",
                    y: "30",
                    width: "134",
                    height: "92",
                    rx: "10",
                    fill: "#113545",
                    stroke: "#7de3c4",
                    "stroke-width": "2"
                  }),
                  _createElementVNode("rect", {
                    x: "41",
                    y: "43",
                    width: "120",
                    height: "66",
                    rx: "4",
                    fill: "#28686e"
                  }),
                  _createElementVNode("circle", {
                    cx: "127",
                    cy: "63",
                    r: "11",
                    fill: "#f5ce8d"
                  }),
                  _createElementVNode("path", {
                    d: "M41 93l24-19 16 10 21-22 37 32 22-13v24q0 4-4 4H45q-4 0-4-4Z",
                    fill: "#46b6a1"
                  }),
                  _createElementVNode("path", {
                    d: "M41 100l30-12 16 5 23-13 13 7 38-12v30q0 4-4 4H45q-4 0-4-4Z",
                    fill: "#194b54"
                  }),
                  _createElementVNode("path", {
                    d: "M41 103l17-6 23 4 35-9 20 5 25-7v15q0 4-4 4H45q-4 0-4-4Z",
                    fill: "#103847"
                  }),
                  _createElementVNode("path", {
                    d: "M46 37h112M46 115h112",
                    stroke: "#8ee7cf",
                    "stroke-width": "4.5",
                    "stroke-dasharray": "6 7"
                  })
                ]),
                _createElementVNode("path", {
                  fill: "#9cffe0",
                  d: "M40 5q1 14 14 15-13 1-14 15-1-14-14-15Q39 19 40 5Zm146 86q1 11 11 12-10 1-11 12-1-11-11-12 10-1 11-12Z"
                }),
                _createElementVNode("circle", {
                  cx: "18",
                  cy: "46",
                  r: "2.5",
                  fill: "#71debf"
                }),
                _createElementVNode("circle", {
                  cx: "202",
                  cy: "25",
                  r: "3",
                  fill: "#ffe49e"
                })
              ]))
            ]),
            (_ctx.bo.total_items)
              ? (_openBlock(), _createElementBlock("div", {
                  key: 1,
                  class: "jo-task"
                }, [
                  _createElementVNode("div", null, [
                    _createElementVNode("strong", null, "115 批量离线"),
                    _createTextVNode(),
                    _createElementVNode("em", {
                      class: _normalizeClass(_ctx.bo.running?'ok':_ctx.bo.paused_reason?'warn':'')
                    }, _toDisplayString(_ctx.bo.cancelling?'取消中':_ctx.bo.running?'运行中':_ctx.bo.status==='completed'?'已完成':_ctx.bo.status==='paused'?'已暂停':'待启动'), 3 /* TEXT, CLASS */)
                  ]),
                  _createElementVNode("div", null, [
                    _createElementVNode("small", null, _toDisplayString(_ctx.bo.next_index) + " / " + _toDisplayString(_ctx.bo.total_items) + "　·　剩余 " + _toDisplayString(_ctx.bo.total_items-_ctx.bo.next_index) + " 项　 " + _toDisplayString((100*_ctx.bo.next_index/_ctx.bo.total_items).toFixed(1)) + "%", 1 /* TEXT */),
                    _createElementVNode("progress", {
                      max: _ctx.bo.total_items,
                      value: _ctx.bo.next_index
                    }, null, 8 /* PROPS */, ["max", "value"])
                  ]),
                  _createElementVNode("div", { class: "jo-actions" }, [
                    _createElementVNode("button", {
                      class: "jo-link",
                      onClick: $event => (_ctx.open('offline'))
                    }, "查看断点", 8 /* PROPS */, ["onClick"]),
                    (_ctx.bo.next_index<_ctx.bo.total_items)
                      ? (_openBlock(), _createElementBlock("button", {
                          key: 0,
                          class: "jo-danger",
                          disabled: _ctx.bo.cancelling||_ctx.submitting,
                          onClick: $event => (_ctx.open('cancelOffline'))
                        }, _toDisplayString(_ctx.bo.cancelling?'取消中…':'取消任务'), 9 /* TEXT, PROPS */, ["disabled", "onClick"]))
                      : _createCommentVNode("v-if", true)
                  ])
                ]))
              : _createCommentVNode("v-if", true),
            (_ctx.notice)
              ? (_openBlock(), _createElementBlock("div", {
                  key: 2,
                  class: "jo-note",
                  role: "status"
                }, _toDisplayString(_ctx.notice), 1 /* TEXT */))
              : _createCommentVNode("v-if", true),
            (_ctx.data.subtitle_prefetch && (_ctx.data.subtitle_prefetch.hits || _ctx.data.subtitle_prefetch.state!=='idle'))
              ? (_openBlock(), _createElementBlock("div", {
                  key: 3,
                  class: "jo-note"
                }, [
                  (_ctx.data.subtitle_prefetch.state!=='idle')
                    ? (_openBlock(), _createElementBlock("span", { key: 0 }, _toDisplayString(_ctx.data.subtitle_prefetch.state==='ready'?'下一部字幕已就绪':'正在提前匹配下一部字幕') + " · ", 1 /* TEXT */))
                    : _createCommentVNode("v-if", true),
                  _createTextVNode("本次运行已复用 " + _toDisplayString(_ctx.data.subtitle_prefetch.hits) + " 部字幕 ", 1 /* TEXT */)
                ]))
              : _createCommentVNode("v-if", true),
            (_ctx.data.manual.running || _ctx.data.retranslate.running)
              ? (_openBlock(), _createElementBlock("div", {
                  key: 4,
                  class: "jo-note jo-work"
                }, [
                  (_ctx.data.manual.running)
                    ? (_openBlock(), _createElementBlock("span", { key: 0 }, [
                        _createTextVNode("手动整理　" + _toDisplayString(_ctx.data.manual.done) + " / " + _toDisplayString(_ctx.data.manual.total) + "　" + _toDisplayString(_ctx.data.manual.current), 1 /* TEXT */),
                        _createElementVNode("progress", {
                          max: _ctx.data.manual.total||1,
                          value: _ctx.data.manual.done
                        }, null, 8 /* PROPS */, ["max", "value"])
                      ]))
                    : _createCommentVNode("v-if", true),
                  (_ctx.data.retranslate.running)
                    ? (_openBlock(), _createElementBlock("span", { key: 1 }, [
                        _createTextVNode("批量重译　" + _toDisplayString(_ctx.data.retranslate.done) + " / " + _toDisplayString(_ctx.data.retranslate.total), 1 /* TEXT */),
                        _createElementVNode("progress", {
                          max: _ctx.data.retranslate.total||1,
                          value: _ctx.data.retranslate.done
                        }, null, 8 /* PROPS */, ["max", "value"])
                      ]))
                    : _createCommentVNode("v-if", true)
                ]))
              : _createCommentVNode("v-if", true),
            (_ctx.busy || _ctx.tasks.error || _ctx.tasks.message)
              ? (_openBlock(), _createElementBlock("p", {
                  key: 5,
                  role: "status",
                  class: "jo-note"
                }, _toDisplayString(_ctx.busy?'任务执行中，完成后自动更新':_ctx.tasks.error||_ctx.tasks.message), 1 /* TEXT */))
              : _createCommentVNode("v-if", true),
            _createElementVNode("section", { class: "jo-panel" }, [
              _createElementVNode("nav", { "aria-label": "刮削记录与服务" }, [
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.tabs, (t) => {
                  return (_openBlock(), _createElementBlock("button", {
                    "aria-pressed": _ctx.section===t[0],
                    key: t[0],
                    class: _normalizeClass({active:_ctx.section===t[0]}),
                    onClick: $event => (_ctx.go(t[0]))
                  }, [
                    _createTextVNode(_toDisplayString(t[1]), 1 /* TEXT */),
                    (t[0]==='issues'&&_ctx.data.issue_total)
                      ? (_openBlock(), _createElementBlock("span", {
                          key: 0,
                          class: "jo-count"
                        }, _toDisplayString(_ctx.data.issue_total), 1 /* TEXT */))
                      : _createCommentVNode("v-if", true)
                  ], 10 /* CLASS, PROPS */, ["aria-pressed", "onClick"]))
                }), 128 /* KEYED_FRAGMENT */))
              ]),
              (['issues','history'].includes(_ctx.section))
                ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
                    _createElementVNode("div", { class: "jo-tools" }, [
                      _createElementVNode("div", { class: "jo-query" }, [
                        _withDirectives(_createElementVNode("input", {
                          "onUpdate:modelValue": $event => ((_ctx.query) = $event),
                          type: "search",
                          placeholder: "搜索番号或文件名",
                          "aria-label": "搜索记录",
                          onInput: $event => (_ctx.search(300))
                        }, null, 40 /* PROPS, NEED_HYDRATION */, ["onUpdate:modelValue", "onInput"]), [
                          [_vModelText, _ctx.query]
                        ]),
                        _withDirectives(_createElementVNode("select", {
                          "onUpdate:modelValue": $event => ((_ctx.state) = $event),
                          onChange: $event => (_ctx.search()),
                          "aria-label": "筛选状态"
                        }, [
                          (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.filters, (o) => {
                            return (_openBlock(), _createElementBlock("option", {
                              value: o[0]
                            }, _toDisplayString(o[1]), 9 /* TEXT, PROPS */, ["value"]))
                          }), 256 /* UNKEYED_FRAGMENT */))
                        ], 40 /* PROPS, NEED_HYDRATION */, ["onUpdate:modelValue", "onChange"]), [
                          [_vModelSelect, _ctx.state]
                        ])
                      ]),
                      _createElementVNode("div", { class: "jo-actions" }, [
                        (_ctx.eligible.length)
                          ? (_openBlock(), _createElementBlock("button", {
                              key: 0,
                              onClick: _ctx.all,
                              disabled: _ctx.loading
                            }, _toDisplayString(_ctx.checked.length===_ctx.eligible.length?'取消选择':'全选本页'), 9 /* TEXT, PROPS */, ["onClick", "disabled"]))
                          : _createCommentVNode("v-if", true),
                        (_ctx.section==='issues')
                          ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                              _createElementVNode("button", {
                                class: "jo-link",
                                disabled: !_ctx.retryable.length||_ctx.busy||_ctx.loading,
                                onClick: $event => (_ctx.open('retry',_ctx.retryable))
                              }, "重试所选 " + _toDisplayString(_ctx.retryable.length), 9 /* TEXT, PROPS */, ["disabled", "onClick"]),
                              _createElementVNode("button", {
                                class: "jo-danger",
                                disabled: !_ctx.checked.length||_ctx.busy||_ctx.loading,
                                onClick: $event => (_ctx.open('dismiss',_ctx.checked))
                              }, "删除所选 " + _toDisplayString(_ctx.checked.length), 9 /* TEXT, PROPS */, ["disabled", "onClick"])
                            ], 64 /* STABLE_FRAGMENT */))
                          : (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
                              (_ctx.eligible.length||_ctx.state==='missing'&&!_ctx.query)
                                ? (_openBlock(), _createElementBlock("button", {
                                    key: 0,
                                    class: "jo-link",
                                    disabled: _ctx.busy||_ctx.loading,
                                    onClick: $event => (_ctx.open('audit',_ctx.checked.length?_ctx.checked:_ctx.eligible))
                                  }, _toDisplayString(_ctx.checked.length?'检查所选 '+_ctx.checked.length:_ctx.eligible.length?'检查本页':'检查最近入库'), 9 /* TEXT, PROPS */, ["disabled", "onClick"]))
                                : _createCommentVNode("v-if", true),
                              (_ctx.checked.length)
                                ? (_openBlock(), _createElementBlock("button", {
                                    key: 1,
                                    disabled: _ctx.busy,
                                    onClick: $event => (_ctx.open('repair',_ctx.checked))
                                  }, "补缺 " + _toDisplayString(_ctx.checked.length), 9 /* TEXT, PROPS */, ["disabled", "onClick"]))
                                : _createCommentVNode("v-if", true),
                              _createElementVNode("button", {
                                onClick: $event => (_ctx.posters=!_ctx.posters)
                              }, [
                                _createVNode(_component_Glyph, {
                                  name: _ctx.posters?'list':'grid'
                                }, null, 8 /* PROPS */, ["name"]),
                                _createTextVNode(" " + _toDisplayString(_ctx.posters?'列表':'海报'), 1 /* TEXT */)
                              ], 8 /* PROPS */, ["onClick"])
                            ], 64 /* STABLE_FRAGMENT */))
                      ])
                    ]),
                    (_ctx.section==='issues'&&!_ctx.data.monitor)
                      ? (_openBlock(), _createElementBlock("p", {
                          key: 0,
                          class: "jo-note warn"
                        }, "115 监控已关闭，安排重试后需启用监控才能执行。"))
                      : _createCommentVNode("v-if", true),
                    (_ctx.loading)
                      ? (_openBlock(), _createElementBlock("div", {
                          key: 1,
                          class: "jo-empty"
                        }, "正在加载…"))
                      : (!_ctx.rows.length)
                        ? (_openBlock(), _createElementBlock("div", {
                            key: 2,
                            class: "jo-empty"
                          }, _toDisplayString(_ctx.state==='missing'&&!_ctx.data.checked?'尚未检查附件。可先检查最近入库的 12 条记录。':_ctx.section==='issues'&&!_ctx.query&&!_ctx.state?'没有待处理任务':'没有匹配的记录'), 1 /* TEXT */))
                        : (_ctx.section==='history'&&_ctx.posters)
                          ? (_openBlock(), _createElementBlock("div", {
                              key: 3,
                              class: "jo-gallery"
                            }, [
                              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.rows, (r) => {
                                return (_openBlock(), _createElementBlock("div", {
                                  key: r.id
                                }, [
                                  _createElementVNode("button", {
                                    onClick: $event => (_ctx.open('detail',[r]))
                                  }, [
                                    _createElementVNode("div", { class: "jo-art" }, [
                                      (r.status==='成功')
                                        ? (_openBlock(), _createBlock(_component_Picture, {
                                            key: 0,
                                            api: _ctx.api,
                                            url: _ctx.root+'poster?history_id='+r.id+'&v='+(r.checked_at||0),
                                            alt: r.number
                                          }, null, 8 /* PROPS */, ["api", "url", "alt"]))
                                        : (_openBlock(), _createElementBlock("span", { key: 1 }, _toDisplayString(r.status), 1 /* TEXT */)),
                                      (r.quality||r.badges)
                                        ? (_openBlock(), _createElementBlock("em", { key: 2 }, _toDisplayString([r.quality,r.badges].filter(Boolean).join(' · ')), 1 /* TEXT */))
                                        : _createCommentVNode("v-if", true)
                                    ]),
                                    _createElementVNode("strong", null, _toDisplayString(r.number), 1 /* TEXT */),
                                    _createElementVNode("small", null, _toDisplayString(r.title||r.entry_type), 1 /* TEXT */)
                                  ], 8 /* PROPS */, ["onClick"]),
                                  (r.status==='成功')
                                    ? _withDirectives((_openBlock(), _createElementBlock("input", {
                                        key: 0,
                                        type: "checkbox",
                                        value: r.id,
                                        "onUpdate:modelValue": $event => ((_ctx.chosen) = $event),
                                        "aria-label": '选择 '+r.number
                                      }, null, 8 /* PROPS */, ["value", "onUpdate:modelValue", "aria-label"])), [
                                        [_vModelCheckbox, _ctx.chosen]
                                      ])
                                    : _createCommentVNode("v-if", true)
                                ]))
                              }), 128 /* KEYED_FRAGMENT */))
                            ]))
                          : (_openBlock(true), _createElementBlock(_Fragment, { key: 4 }, _renderList(_ctx.rows, (r) => {
                              return (_openBlock(), _createElementBlock("article", {
                                class: _normalizeClass(["jo-row", {selected:_ctx.chosen.includes(r.id)}]),
                                key: _ctx.section+r.id
                              }, [
                                (_ctx.eligible.includes(r))
                                  ? _withDirectives((_openBlock(), _createElementBlock("input", {
                                      key: 0,
                                      type: "checkbox",
                                      "onUpdate:modelValue": $event => ((_ctx.chosen) = $event),
                                      value: r.id,
                                      "aria-label": '选择记录 '+r.id
                                    }, null, 8 /* PROPS */, ["onUpdate:modelValue", "value", "aria-label"])), [
                                      [_vModelCheckbox, _ctx.chosen]
                                    ])
                                  : (_openBlock(), _createElementBlock("div", {
                                      key: 1,
                                      class: "jo-spacer"
                                    })),
                                (_ctx.section==='issues')
                                  ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
                                      _createElementVNode("div", {
                                        class: _normalizeClass(["jo-tile", {warn:r.retry_at<0}])
                                      }, [
                                        _createVNode(_component_Glyph, {
                                          name: r.reason==='network'?'pulse':r.reason==='number'?'edit':'pending'
                                        }, null, 8 /* PROPS */, ["name"])
                                      ], 2 /* CLASS */),
                                      _createElementVNode("div", { class: "jo-name" }, [
                                        _createElementVNode("div", { class: "jo-line" }, [
                                          _createElementVNode("strong", {
                                            title: _ctx.short(r.src)
                                          }, _toDisplayString(_ctx.short(r.src)), 9 /* TEXT, PROPS */, ["title"]),
                                          _createElementVNode("em", {
                                            class: _normalizeClass(r.inflight||r.retry_at===0?'ok':r.retry_at<0?'warn':'')
                                          }, _toDisplayString(r.inflight?'整理中':r.retry_at===0?'已安排重试':r.label), 3 /* TEXT, CLASS */)
                                        ]),
                                        (_ctx.localIssue(r))
                                          ? (_openBlock(), _createElementBlock("small", { key: 0 }, "qB / 本地 · " + _toDisplayString(r.progress||r.target), 1 /* TEXT */))
                                          : (_openBlock(), _createElementBlock("small", { key: 1 }, [
                                              _createTextVNode("115 转存 · 已尝试 " + _toDisplayString(r.attempts) + " 次", 1 /* TEXT */),
                                              (r.corrected)
                                                ? (_openBlock(), _createElementBlock("span", { key: 0 }, " · " + _toDisplayString(r.corrected), 1 /* TEXT */))
                                                : _createCommentVNode("v-if", true)
                                            ]))
                                      ]),
                                      _createElementVNode("div", { class: "jo-meta" }, [
                                        _createVNode(_component_Glyph, { name: "clock" }),
                                        _createTextVNode(_toDisplayString(r.inflight?'已在队列中':r.retry_at<0&&_ctx.canRetry(r)?'可手动重试':_ctx.when(r.retry_at)), 1 /* TEXT */)
                                      ]),
                                      _createElementVNode("div", { class: "jo-actions" }, [
                                        _createElementVNode("button", {
                                          onClick: $event => (_ctx.open('detail',[r]))
                                        }, "详情", 8 /* PROPS */, ["onClick"]),
                                        (_ctx.canRetry(r))
                                          ? (_openBlock(), _createElementBlock("button", {
                                              key: 0,
                                              class: "jo-link",
                                              disabled: _ctx.busy,
                                              onClick: $event => (_ctx.open('retry',[r]))
                                            }, "手动重试", 8 /* PROPS */, ["disabled", "onClick"]))
                                          : (r.reason==='number'&&r.retry_at!==0)
                                            ? (_openBlock(), _createElementBlock("button", {
                                                key: 1,
                                                class: "jo-link",
                                                onClick: $event => (_ctx.open('correct',[r]))
                                              }, "改番号", 8 /* PROPS */, ["onClick"]))
                                            : _createCommentVNode("v-if", true)
                                      ])
                                    ], 64 /* STABLE_FRAGMENT */))
                                  : (_openBlock(), _createElementBlock(_Fragment, { key: 3 }, [
                                      (r.status==='成功')
                                        ? (_openBlock(), _createElementBlock("button", {
                                            key: 0,
                                            class: "jo-cover",
                                            onClick: $event => (_ctx.open('detail',[r])),
                                            "aria-label": '查看 '+r.number
                                          }, [
                                            _createVNode(_component_Picture, {
                                              api: _ctx.api,
                                              url: _ctx.root+'poster?history_id='+r.id+'&v='+(r.checked_at||0),
                                              alt: r.number
                                            }, null, 8 /* PROPS */, ["api", "url", "alt"])
                                          ], 8 /* PROPS */, ["onClick", "aria-label"]))
                                        : (_openBlock(), _createElementBlock("div", {
                                            key: 1,
                                            class: "jo-tile"
                                          }, [
                                            _createVNode(_component_Glyph, { name: "film" })
                                          ])),
                                      _createElementVNode("div", { class: "jo-name" }, [
                                        _createElementVNode("div", { class: "jo-line" }, [
                                          _createElementVNode("strong", null, _toDisplayString(r.number||_ctx.short(r.src_path)), 1 /* TEXT */),
                                          _createElementVNode("em", {
                                            class: _normalizeClass(r.status==='成功'?'ok':'warn')
                                          }, _toDisplayString(r.status), 3 /* TEXT, CLASS */),
                                          _createElementVNode("span", { class: "jo-tag" }, _toDisplayString([r.quality,r.badges].filter(Boolean).join(' · ')), 1 /* TEXT */)
                                        ]),
                                        (r.title)
                                          ? (_openBlock(), _createElementBlock("div", {
                                              key: 0,
                                              class: "jo-caption",
                                              title: r.title
                                            }, _toDisplayString(r.title), 9 /* TEXT, PROPS */, ["title"]))
                                          : _createCommentVNode("v-if", true),
                                        _createElementVNode("small", null, _toDisplayString([r.created_at,r.entry_type,r.subtitle_source].filter(Boolean).join(' · ')), 1 /* TEXT */)
                                      ]),
                                      _createElementVNode("div", {
                                        class: _normalizeClass(["jo-meta", {missing:r.checked_at&&(_ctx.missing(r.check)||r.check?.video===false)}])
                                      }, [
                                        _createVNode(_component_Glyph, { name: "folder" }),
                                        _createTextVNode(_toDisplayString(r.check?.video===false?'视频缺失':r.checked_at?(_ctx.missing(r.check)?'缺 '+_ctx.missing(r.check):'附件齐全'):'附件未检查'), 1 /* TEXT */)
                                      ], 2 /* CLASS */),
                                      _createElementVNode("div", { class: "jo-actions" }, [
                                        _createElementVNode("button", {
                                          onClick: $event => (_ctx.open('detail',[r]))
                                        }, "详情", 8 /* PROPS */, ["onClick"]),
                                        (r.status==='成功')
                                          ? (_openBlock(), _createElementBlock("button", {
                                              key: 0,
                                              class: "jo-link",
                                              disabled: _ctx.busy,
                                              onClick: $event => (_ctx.open(r.check.subtitle===false?'subtitle':'repair',[r]))
                                            }, _toDisplayString(r.check.subtitle===false?'补字幕':'补缺'), 9 /* TEXT, PROPS */, ["disabled", "onClick"]))
                                          : _createCommentVNode("v-if", true)
                                      ])
                                    ], 64 /* STABLE_FRAGMENT */))
                              ], 2 /* CLASS */))
                            }), 128 /* KEYED_FRAGMENT */)),
                    _createElementVNode("footer", null, [
                      _createElementVNode("small", null, "共 " + _toDisplayString(_ctx.total) + " 条 · 第 " + _toDisplayString(_ctx.page) + " / " + _toDisplayString(Math.max(1,Math.ceil(_ctx.total/12))) + " 页", 1 /* TEXT */),
                      _createElementVNode("div", { class: "jo-actions" }, [
                        _createElementVNode("button", {
                          disabled: _ctx.loading||_ctx.page<=1,
                          onClick: $event => (_ctx.next(-1))
                        }, "上一页", 8 /* PROPS */, ["disabled", "onClick"]),
                        _createElementVNode("button", {
                          disabled: _ctx.loading||_ctx.page*12>=_ctx.total,
                          onClick: $event => (_ctx.next(1))
                        }, "下一页", 8 /* PROPS */, ["disabled", "onClick"])
                      ])
                    ])
                  ], 64 /* STABLE_FRAGMENT */))
                : _createCommentVNode("v-if", true),
              (_ctx.section==='ltx')
                ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                    _createElementVNode("div", { class: "jo-tools" }, [
                      _createElementVNode("strong", null, "馒头下载预览"),
                      _createElementVNode("button", {
                        class: "jo-primary",
                        onClick: _ctx.previewLtx,
                        disabled: _ctx.previewing
                      }, _toDisplayString(_ctx.previewing?'正在查询…':'查询候选'), 9 /* TEXT, PROPS */, ["onClick", "disabled"])
                    ]),
                    _createElementVNode("p", { class: "jo-note" }, "按保存的目录规则试算前 10 部。只查询，不推种。旧片以历史和本地镜像为线索，入库时再核对实物。全局替换在设置 → 基础设置 → 自动整理目标已存在处理。"),
                    (_ctx.plan&&!_ctx.plan.success)
                      ? (_openBlock(), _createElementBlock("p", {
                          key: 0,
                          class: "jo-note warn"
                        }, _toDisplayString(_ctx.plan.error||_ctx.plan.reason||'查询未完成'), 1 /* TEXT */))
                      : (_ctx.plan)
                        ? (_openBlock(), _createElementBlock("div", {
                            key: 1,
                            class: "jo-upgrades"
                          }, [
                            _createElementVNode("b", null, "新增 " + _toDisplayString(_ctx.plan.add) + "　升级 " + _toDisplayString(_ctx.plan.upgrade) + "　跳过 " + _toDisplayString(Object.values(_ctx.plan.skipped).reduce((a,b)=>a+b,0)), 1 /* TEXT */),
                            _createElementVNode("p", null, "替换" + _toDisplayString(_ctx.plan.replacement_enabled?'已开启':'未开启') + " · 可用 " + _toDisplayString(_ctx.plan.disk_free_gb) + " GiB · 在途预留 " + _toDisplayString(_ctx.plan.reserved_gb) + " GiB · 最低保留 " + _toDisplayString(_ctx.plan.minimum_gb) + " GiB · 下载空位 " + _toDisplayString(_ctx.plan.allowed_slots), 1 /* TEXT */),
                            (_ctx.plan.rate_limited)
                              ? (_openBlock(), _createElementBlock("p", { key: 0 }, "站点限流，仅展示已查询的部分。"))
                              : _createCommentVNode("v-if", true),
                            (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.plan.skipped, (count, key) => {
                              return (_openBlock(), _createElementBlock("small", { key: key }, _toDisplayString(_ctx.reasons[key]) + " " + _toDisplayString(count) + "　", 1 /* TEXT */))
                            }), 128 /* KEYED_FRAGMENT */)),
                            (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.plan.items, (item) => {
                              return (_openBlock(), _createElementBlock("div", {
                                key: item.number
                              }, [
                                _createElementVNode("b", null, _toDisplayString(item.number) + " · " + _toDisplayString(item.action==='upgrade'?'升级':'新增') + " · " + _toDisplayString(item.size_gb) + " GiB", 1 /* TEXT */),
                                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(item.old, (path) => {
                                  return (_openBlock(), _createElementBlock("p", null, _toDisplayString(path) + " → " + _toDisplayString(item.destination), 1 /* TEXT */))
                                }), 256 /* UNKEYED_FRAGMENT */))
                              ]))
                            }), 128 /* KEYED_FRAGMENT */)),
                            (_ctx.plan.examples?.length)
                              ? (_openBlock(), _createElementBlock("details", { key: 1 }, [
                                  _createElementVNode("summary", null, "查看跳过示例"),
                                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.plan.examples, (r) => {
                                    return (_openBlock(), _createElementBlock("p", null, _toDisplayString(r.number) + " · " + _toDisplayString(_ctx.reasons[r.reason]), 1 /* TEXT */))
                                  }), 256 /* UNKEYED_FRAGMENT */))
                                ]))
                              : _createCommentVNode("v-if", true)
                          ]))
                        : _createCommentVNode("v-if", true)
                  ], 64 /* STABLE_FRAGMENT */))
                : _createCommentVNode("v-if", true),
              (_ctx.section==='replacements')
                ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
                    (!_ctx.data.upgrades?.length)
                      ? (_openBlock(), _createElementBlock("p", {
                          key: 0,
                          class: "jo-empty"
                        }, "暂无替换记录。可在基础设置的「自动整理目标已存在处理」中开启。"))
                      : (_openBlock(), _createElementBlock("div", {
                          key: 1,
                          class: "jo-upgrades"
                        }, [
                          _createElementVNode("b", null, "所有来源的替换记录"),
                          (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.data.upgrades, (r) => {
                            return (_openBlock(), _createElementBlock("div", null, [
                              _createTextVNode(_toDisplayString(r.number) + " · " + _toDisplayString(r.origin||"馒头") + " · " + _toDisplayString(_ctx.phases[r.phase]) + " " + _toDisplayString(r.reason), 1 /* TEXT */),
                              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(r.rollback, (move) => {
                                return (_openBlock(), _createElementBlock("p", null, [
                                  _createTextVNode(_toDisplayString(move[0]) + " → " + _toDisplayString(move[1]), 1 /* TEXT */),
                                  (move[2])
                                    ? (_openBlock(), _createElementBlock("span", { key: 0 }, " · 镜像 " + _toDisplayString(move[2]), 1 /* TEXT */))
                                    : _createCommentVNode("v-if", true)
                                ]))
                              }), 256 /* UNKEYED_FRAGMENT */))
                            ]))
                          }), 256 /* UNKEYED_FRAGMENT */))
                        ]))
                  ], 64 /* STABLE_FRAGMENT */))
                : _createCommentVNode("v-if", true),
              (_ctx.section==='services')
                ? (_openBlock(), _createElementBlock(_Fragment, { key: 3 }, [
                    _createElementVNode("div", { class: "jo-tools" }, [
                      _createElementVNode("div", { class: "jo-query" }, [
                        _withDirectives(_createElementVNode("input", {
                          "onUpdate:modelValue": $event => ((_ctx.query) = $event),
                          type: "search",
                          placeholder: "搜索服务或来源",
                          "aria-label": "搜索服务"
                        }, null, 8 /* PROPS */, ["onUpdate:modelValue"]), [
                          [_vModelText, _ctx.query]
                        ]),
                        _withDirectives(_createElementVNode("select", {
                          "onUpdate:modelValue": $event => ((_ctx.state) = $event),
                          "aria-label": "筛选服务"
                        }, [
                          _createElementVNode("option", { value: "" }, "全部服务"),
                          _createElementVNode("option", { value: "cooling" }, "冷却中"),
                          _createElementVNode("option", { value: "active" }, "已启用")
                        ], 8 /* PROPS */, ["onUpdate:modelValue"]), [
                          [_vModelSelect, _ctx.state]
                        ])
                      ]),
                      _createElementVNode("button", {
                        class: "jo-link",
                        disabled: _ctx.checking||!_ctx.data.sites.length,
                        onClick: $event => (_ctx.test(_ctx.data.sites))
                      }, _toDisplayString(_ctx.checking?'检测中…':'检测全部已启用来源'), 9 /* TEXT, PROPS */, ["disabled", "onClick"])
                    ]),
                    _createElementVNode("div", { class: "jo-note" }, [
                      _createElementVNode("small", null, "来源检测只检查站点响应，命中率按实际刮削统计。测试翻译会提交一条示例短句。")
                    ]),
                    (_ctx.results.length)
                      ? (_openBlock(), _createElementBlock("div", {
                          key: 0,
                          class: "jo-note"
                        }, [
                          (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.results, (line) => {
                            return (_openBlock(), _createElementBlock("div", null, _toDisplayString(line), 1 /* TEXT */))
                          }), 256 /* UNKEYED_FRAGMENT */))
                        ]))
                      : _createCommentVNode("v-if", true),
                    (!_ctx.filteredServices.length)
                      ? (_openBlock(), _createElementBlock("div", {
                          key: 1,
                          class: "jo-empty"
                        }, "没有匹配的服务"))
                      : _createCommentVNode("v-if", true),
                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.filteredServices, (s) => {
                      return (_openBlock(), _createElementBlock("div", {
                        class: "jo-row jo-service",
                        key: s.name
                      }, [
                        _createElementVNode("div", { class: "jo-tile" }, [
                          _createVNode(_component_Glyph, {
                            name: s.probe==='ai'?'translate':s.probe==='115'?'folder':'pulse'
                          }, null, 8 /* PROPS */, ["name"])
                        ]),
                        _createElementVNode("strong", null, _toDisplayString(s.name), 1 /* TEXT */),
                        _createElementVNode("span", null, [
                          _createElementVNode("em", {
                            class: _normalizeClass(s.state==='冷却中'?'warn':(s.state==='已启用'||s.state==='已配置')?'ok':'')
                          }, _toDisplayString(s.state), 3 /* TEXT, CLASS */)
                        ]),
                        _createElementVNode("span", null, [
                          _createTextVNode(_toDisplayString(s.text), 1 /* TEXT */),
                          (s.state==='冷却中')
                            ? (_openBlock(), _createElementBlock("small", { key: 0 }, _toDisplayString(_ctx.when(s.until)) + " 后恢复", 1 /* TEXT */))
                            : _createCommentVNode("v-if", true)
                        ]),
                        _createElementVNode("div", { class: "jo-actions" }, [
                          (s.probe)
                            ? (_openBlock(), _createElementBlock("button", {
                                key: 0,
                                onClick: $event => (_ctx.test([s.probe])),
                                disabled: _ctx.checking
                              }, _toDisplayString(s.probe==='115'?'查询额度':s.probe==='ai'?'测试翻译':'测试连接'), 9 /* TEXT, PROPS */, ["onClick", "disabled"]))
                            : _createCommentVNode("v-if", true)
                        ])
                      ]))
                    }), 128 /* KEYED_FRAGMENT */))
                  ], 64 /* STABLE_FRAGMENT */))
                : _createCommentVNode("v-if", true),
              (_ctx.section==='report')
                ? (_openBlock(), _createElementBlock(_Fragment, { key: 4 }, [
                    _createElementVNode("div", { class: "jo-tools" }, [
                      _createElementVNode("strong", null, "最近一次维护记录"),
                      (!_ctx.tasks.before)
                        ? (_openBlock(), _createElementBlock("button", {
                            key: 0,
                            class: "jo-link",
                            onClick: $event => (_ctx.open('audit')),
                            disabled: _ctx.busy
                          }, "检查最近入库", 8 /* PROPS */, ["onClick", "disabled"]))
                        : _createCommentVNode("v-if", true),
                      (_ctx.tasks.before)
                        ? (_openBlock(), _createElementBlock("button", {
                            key: 1,
                            class: "jo-link",
                            onClick: $event => (_ctx.open('audit',[],_ctx.tasks.before)),
                            disabled: _ctx.busy
                          }, "继续检查下一批", 8 /* PROPS */, ["onClick", "disabled"]))
                        : _createCommentVNode("v-if", true)
                    ]),
                    (!_ctx.tasks.items?.length)
                      ? (_openBlock(), _createElementBlock("div", {
                          key: 0,
                          class: "jo-empty"
                        }, _toDisplayString(_ctx.tasks.error||_ctx.tasks.message||'尚无维护记录'), 1 /* TEXT */))
                      : _createCommentVNode("v-if", true),
                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.tasks.items, (r) => {
                      return (_openBlock(), _createElementBlock("div", { class: "jo-result" }, [
                        _createElementVNode("b", null, _toDisplayString(r.number||_ctx.short(r.path)), 1 /* TEXT */),
                        _createTextVNode("　" + _toDisplayString(r.dest?'预计目标 '+r.dest:_ctx.reportLine(r)), 1 /* TEXT */),
                        _createElementVNode("small", null, _toDisplayString(r.path) + "　" + _toDisplayString(r.quality) + " " + _toDisplayString(r.version) + " " + _toDisplayString(r.size?(r.size/1073741824).toFixed(2)+' GB':'') + " " + _toDisplayString(r.languages?.join(' / ')), 1 /* TEXT */),
                        (r.subs)
                          ? (_openBlock(), _createElementBlock("small", { key: 0 }, "关联字幕 " + _toDisplayString(r.subs.length) + " 份 · " + _toDisplayString(r.cleanup?'可能清理来源':'保留来源'), 1 /* TEXT */))
                          : _createCommentVNode("v-if", true)
                      ]))
                    }), 256 /* UNKEYED_FRAGMENT */))
                  ], 64 /* STABLE_FRAGMENT */))
                : _createCommentVNode("v-if", true)
            ])
          ], 64 /* STABLE_FRAGMENT */))
        : _createCommentVNode("v-if", true)
    ], 8 /* PROPS */, ["inert"]),
    (_ctx.modal)
      ? (_openBlock(), _createElementBlock("div", {
          key: 0,
          class: "jo-shade",
          onClick: _withModifiers($event => (!_ctx.submitting && (_ctx.modal=null)), ["self"])
        }, [
          _createElementVNode("div", {
            class: "jo-modal",
            role: "dialog",
            "aria-modal": "true",
            "aria-labelledby": "jo-dialog-title"
          }, [
            _createElementVNode("div", { class: "jo-tools" }, [
              _createElementVNode("strong", { id: "jo-dialog-title" }, _toDisplayString(_ctx.actions[_ctx.modal.action]||(_ctx.modal.action==='offline'?'115 离线断点':'记录详情')), 1 /* TEXT */),
              _createElementVNode("button", {
                class: "jo-close",
                "aria-label": "关闭详情",
                disabled: _ctx.submitting,
                onClick: $event => (_ctx.modal=null)
              }, [
                _createVNode(_component_Glyph, { name: "close" })
              ], 8 /* PROPS */, ["disabled", "onClick"])
            ]),
            _createElementVNode("div", { class: "jo-body" }, [
              (_ctx.modal.action==='offline')
                ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
                    _createElementVNode("p", null, _toDisplayString(_ctx.bo.paused_reason||'没有暂停原因'), 1 /* TEXT */),
                    _createElementVNode("aside", null, [
                      _createTextVNode("已提交 " + _toDisplayString(_ctx.bo.submitted) + " 项 · 已存在 " + _toDisplayString(_ctx.bo.already_in_115) + " 项", 1 /* TEXT */),
                      _createElementVNode("br"),
                      _createTextVNode("失败 " + _toDisplayString(_ctx.bo.failed_count||0) + " 项", 1 /* TEXT */),
                      (_ctx.bo.next_index<_ctx.bo.total_items)
                        ? (_openBlock(), _createElementBlock("span", { key: 0 }, " · 下次从第 " + _toDisplayString(_ctx.bo.next_index+1) + " 项继续", 1 /* TEXT */))
                        : _createCommentVNode("v-if", true),
                      _createElementVNode("br"),
                      _createTextVNode("上次更新 " + _toDisplayString(_ctx.bo.updated_at), 1 /* TEXT */),
                      _createElementVNode("br"),
                      _createTextVNode("自动续传" + _toDisplayString(_ctx.data.resume?'已开启':'已关闭'), 1 /* TEXT */)
                    ]),
                    _createElementVNode("small", null, "查看断点不会触发下载。可在设置的自动任务中管理离线队列。")
                  ], 64 /* STABLE_FRAGMENT */))
                : (_ctx.modal.action==='cancelOffline')
                  ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                      _createElementVNode("p", null, "确定停止这批任务吗？取消后不再自动续传。"),
                      _createElementVNode("aside", null, [
                        _createTextVNode("剩余 " + _toDisplayString(_ctx.modal.offline.total_items-_ctx.modal.offline.next_index) + " 项 · 已提交 " + _toDisplayString(_ctx.modal.offline.submitted) + " 项", 1 /* TEXT */),
                        _createElementVNode("br"),
                        _createTextVNode("队列和断点将移入本地备份。已提交给 115 的任务和现有文件都会保留。")
                      ]),
                      (_ctx.modal.offline.running)
                        ? (_openBlock(), _createElementBlock("p", { key: 0 }, "正在提交的这一批可能会完成，后续批次将停止。"))
                        : _createCommentVNode("v-if", true),
                      (_ctx.modal.error)
                        ? (_openBlock(), _createElementBlock("p", {
                            key: 1,
                            class: "warn",
                            role: "alert"
                          }, _toDisplayString(_ctx.modal.error), 1 /* TEXT */))
                        : _createCommentVNode("v-if", true),
                      _createElementVNode("div", { class: "jo-actions" }, [
                        _createElementVNode("button", {
                          disabled: _ctx.submitting,
                          onClick: $event => (_ctx.modal=null)
                        }, "保留任务", 8 /* PROPS */, ["disabled", "onClick"]),
                        _createElementVNode("button", {
                          class: "jo-danger",
                          disabled: _ctx.submitting,
                          onClick: _ctx.cancelOffline
                        }, _toDisplayString(_ctx.submitting?'正在取消…':'确认取消任务'), 9 /* TEXT, PROPS */, ["disabled", "onClick"])
                      ])
                    ], 64 /* STABLE_FRAGMENT */))
                  : (_ctx.modal.action==='detail')
                    ? (_openBlock(true), _createElementBlock(_Fragment, { key: 2 }, _renderList(_ctx.modal.items, (r) => {
                        return (_openBlock(), _createElementBlock("div", null, [
                          (r.status==='成功')
                            ? (_openBlock(), _createElementBlock("div", {
                                key: 0,
                                class: "jo-detail-cover"
                              }, [
                                _createVNode(_component_Picture, {
                                  api: _ctx.api,
                                  url: _ctx.root+'poster?history_id='+r.id+'&v='+(r.checked_at||0),
                                  alt: r.number
                                }, null, 8 /* PROPS */, ["api", "url", "alt"])
                              ]))
                            : _createCommentVNode("v-if", true),
                          _createElementVNode("b", null, _toDisplayString(r.number||_ctx.short(r.src)), 1 /* TEXT */),
                          _createTextVNode(" · " + _toDisplayString(r.label||r.status), 1 /* TEXT */),
                          _createElementVNode("p", null, _toDisplayString(r.title||r.message), 1 /* TEXT */),
                          (r.title&&r.message)
                            ? (_openBlock(), _createElementBlock("p", { key: 1 }, _toDisplayString(r.message), 1 /* TEXT */))
                            : _createCommentVNode("v-if", true),
                          (r.reason)
                            ? (_openBlock(), _createElementBlock("p", { key: 2 }, [
                                _createTextVNode(_toDisplayString(_ctx.hints[r.reason]), 1 /* TEXT */),
                                (r.corrected)
                                  ? (_openBlock(), _createElementBlock("small", { key: 0 }, "指定番号　" + _toDisplayString(r.corrected), 1 /* TEXT */))
                                  : _createCommentVNode("v-if", true)
                              ]))
                            : _createCommentVNode("v-if", true),
                          _createElementVNode("aside", null, [
                            _createTextVNode("来源　" + _toDisplayString(r.src||r.src_path||'未知'), 1 /* TEXT */),
                            _createElementVNode("br"),
                            _createTextVNode(_toDisplayString(_ctx.localIssue(r)?'原因':'目标') + "　" + _toDisplayString(r.target||r.dest_path||'暂无'), 1 /* TEXT */),
                            _createElementVNode("br"),
                            _createTextVNode("记录编号　" + _toDisplayString(r.id), 1 /* TEXT */)
                          ]),
                          (r.src&&r.retry_at!==0)
                            ? (_openBlock(), _createElementBlock("div", {
                                key: 3,
                                class: "jo-actions"
                              }, [
                                (_ctx.canCorrect(r))
                                  ? (_openBlock(), _createElementBlock("button", {
                                      key: 0,
                                      onClick: $event => (_ctx.open('correct',[r]))
                                    }, "修改番号", 8 /* PROPS */, ["onClick"]))
                                  : _createCommentVNode("v-if", true),
                                (_ctx.canRetry(r))
                                  ? (_openBlock(), _createElementBlock("button", {
                                      key: 1,
                                      class: "jo-link",
                                      onClick: $event => (_ctx.open('retry',[r]))
                                    }, "手动重试", 8 /* PROPS */, ["onClick"]))
                                  : _createCommentVNode("v-if", true),
                                (['subtitle','verify','conflict'].includes(r.reason))
                                  ? (_openBlock(), _createElementBlock("button", {
                                      key: 2,
                                      onClick: $event => (_ctx.open('review',[r]))
                                    }, "已人工复核", 8 /* PROPS */, ["onClick"]))
                                  : _createCommentVNode("v-if", true)
                              ]))
                            : _createCommentVNode("v-if", true),
                          (r.reason)
                            ? (_openBlock(), _createElementBlock("button", {
                                key: 4,
                                class: "jo-danger",
                                disabled: _ctx.busy,
                                onClick: $event => (_ctx.open('dismiss',[r]))
                              }, "删除记录", 8 /* PROPS */, ["disabled", "onClick"]))
                            : _createCommentVNode("v-if", true),
                          (r.status==='成功')
                            ? (_openBlock(), _createElementBlock(_Fragment, { key: 5 }, [
                                _createElementVNode("p", null, _toDisplayString(r.checked_at?_ctx.reportLine(r.check):'尚未检查附件') + "　" + _toDisplayString(r.check.size?(r.check.size/1073741824).toFixed(2)+' GB':''), 1 /* TEXT */),
                                _createElementVNode("div", { class: "jo-actions" }, [
                                  (_openBlock(), _createElementBlock(_Fragment, null, _renderList(['audit','subtitle','repair','rescrape','translate','poster'], (a) => {
                                    return _createElementVNode("button", {
                                      onClick: $event => (_ctx.open(a,[r])),
                                      disabled: _ctx.busy
                                    }, _toDisplayString(_ctx.actions[a]), 9 /* TEXT, PROPS */, ["onClick", "disabled"])
                                  }), 64 /* STABLE_FRAGMENT */))
                                ])
                              ], 64 /* STABLE_FRAGMENT */))
                            : _createCommentVNode("v-if", true)
                        ]))
                      }), 256 /* UNKEYED_FRAGMENT */))
                    : (_ctx.modal.action==='retry'&&_ctx.modal.results)
                      ? (_openBlock(), _createElementBlock(_Fragment, { key: 3 }, [
                          _createElementVNode("p", null, _toDisplayString(_ctx.modal.summary), 1 /* TEXT */),
                          _createElementVNode("aside", null, [
                            (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.modal.results, (e) => {
                              return (_openBlock(), _createElementBlock("div", {
                                class: _normalizeClass({warn:!e.ok})
                              }, _toDisplayString(_ctx.short(e.row.src)) + " · " + _toDisplayString(e.reason), 3 /* TEXT, CLASS */))
                            }), 256 /* UNKEYED_FRAGMENT */))
                          ]),
                          _createElementVNode("button", {
                            disabled: _ctx.submitting,
                            onClick: $event => (_ctx.modal=null)
                          }, "知道了", 8 /* PROPS */, ["disabled", "onClick"])
                        ], 64 /* STABLE_FRAGMENT */))
                      : (_ctx.modal.action==='dismiss')
                        ? (_openBlock(), _createElementBlock(_Fragment, { key: 4 }, [
                            (_ctx.modal.results)
                              ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
                                  _createElementVNode("p", null, _toDisplayString(_ctx.modal.summary), 1 /* TEXT */),
                                  _createElementVNode("aside", null, [
                                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.modal.results, (e) => {
                                      return (_openBlock(), _createElementBlock("div", null, _toDisplayString(_ctx.short(e.row.src)) + " · " + _toDisplayString(e.reason), 1 /* TEXT */))
                                    }), 256 /* UNKEYED_FRAGMENT */))
                                  ]),
                                  _createElementVNode("button", {
                                    onClick: $event => (_ctx.modal=null)
                                  }, "知道了", 8 /* PROPS */, ["onClick"])
                                ], 64 /* STABLE_FRAGMENT */))
                              : (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                                  _createElementVNode("p", null, "已选 " + _toDisplayString(_ctx.modal.items.length) + " 条。" + _toDisplayString(_ctx.details.dismiss), 1 /* TEXT */),
                                  _createElementVNode("aside", null, [
                                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.modal.items, (r) => {
                                      return (_openBlock(), _createElementBlock("div", null, _toDisplayString(_ctx.localIssue(r)?'qB / 本地':'115') + " · " + _toDisplayString(r.src), 1 /* TEXT */))
                                    }), 256 /* UNKEYED_FRAGMENT */))
                                  ]),
                                  _createElementVNode("label", null, [
                                    _withDirectives(_createElementVNode("input", {
                                      type: "checkbox",
                                      "onUpdate:modelValue": $event => ((_ctx.modal.files) = $event),
                                      disabled: _ctx.submitting||!_ctx.modal.items.every(_ctx.canDeleteFile)
                                    }, null, 8 /* PROPS */, ["onUpdate:modelValue", "disabled"]), [
                                      [_vModelCheckbox, _ctx.modal.files]
                                    ]),
                                    _createTextVNode(" 同时删除源文件")
                                  ]),
                                  (!_ctx.modal.items.every(_ctx.canDeleteFile))
                                    ? (_openBlock(), _createElementBlock("p", { key: 0 }, "包含已安排、超时或需复核的项目，只能删除记录。请单独选择可删除的文件。"))
                                    : _createCommentVNode("v-if", true),
                                  (_ctx.modal.files)
                                    ? (_openBlock(), _createElementBlock("p", {
                                        key: 1,
                                        class: "warn",
                                        role: "alert"
                                      }, "源视频可能无法恢复。qB 单文件任务会连同种子任务一起删除。保留片库、字幕和目录，无法核实的项目保留并列出原因。"))
                                    : _createCommentVNode("v-if", true),
                                  _createElementVNode("div", { class: "jo-actions" }, [
                                    _createElementVNode("button", {
                                      disabled: _ctx.submitting,
                                      onClick: $event => (_ctx.modal=null)
                                    }, "取消", 8 /* PROPS */, ["disabled", "onClick"]),
                                    _createElementVNode("button", {
                                      class: "jo-danger",
                                      disabled: _ctx.busy||!_ctx.data.enabled,
                                      onClick: _ctx.submit
                                    }, _toDisplayString(_ctx.submitting?'正在处理…':_ctx.modal.files?'确认删除记录和源文件':'仅删除记录'), 9 /* TEXT, PROPS */, ["disabled", "onClick"])
                                  ])
                                ], 64 /* STABLE_FRAGMENT */))
                          ], 64 /* STABLE_FRAGMENT */))
                        : (_openBlock(), _createElementBlock(_Fragment, { key: 5 }, [
                            _createElementVNode("p", null, _toDisplayString(_ctx.details[_ctx.modal.action]), 1 /* TEXT */),
                            _createElementVNode("aside", null, [
                              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.modal.items, (r) => {
                                return (_openBlock(), _createElementBlock("div", null, _toDisplayString(r.src?_ctx.short(r.src):_ctx.short(r.dest_path)||r.number), 1 /* TEXT */))
                              }), 256 /* UNKEYED_FRAGMENT */)),
                              (!_ctx.modal.items.length)
                                ? (_openBlock(), _createElementBlock("div", { key: 0 }, _toDisplayString(_ctx.modal.before?'接着上次检查':'最近入库') + " · 最多 12 条", 1 /* TEXT */))
                                : _createCommentVNode("v-if", true)
                            ]),
                            (_ctx.modal.action==='correct')
                              ? (_openBlock(), _createElementBlock("label", { key: 0 }, [
                                  _createTextVNode("正确番号"),
                                  _withDirectives(_createElementVNode("input", {
                                    "onUpdate:modelValue": $event => ((_ctx.number) = $event),
                                    placeholder: "例 TEST-101",
                                    maxlength: "60",
                                    onKeyup: _withKeys($event => (_ctx.submit()), ["enter"])
                                  }, null, 40 /* PROPS, NEED_HYDRATION */, ["onUpdate:modelValue", "onKeyup"]), [
                                    [_vModelText, _ctx.number]
                                  ])
                                ]))
                              : _createCommentVNode("v-if", true),
                            (_ctx.modal.error)
                              ? (_openBlock(), _createElementBlock("p", {
                                  key: 1,
                                  class: "warn",
                                  role: "alert"
                                }, _toDisplayString(_ctx.modal.error), 1 /* TEXT */))
                              : _createCommentVNode("v-if", true),
                            _createElementVNode("div", { class: "jo-actions" }, [
                              _createElementVNode("button", {
                                disabled: _ctx.submitting,
                                onClick: $event => (_ctx.modal=null)
                              }, "取消", 8 /* PROPS */, ["disabled", "onClick"]),
                              _createElementVNode("button", {
                                class: "jo-primary",
                                disabled: _ctx.busy||!_ctx.data.enabled,
                                onClick: _ctx.submit
                              }, "确认" + _toDisplayString(_ctx.actions[_ctx.modal.action]), 9 /* TEXT, PROPS */, ["disabled", "onClick"])
                            ])
                          ], 64 /* STABLE_FRAGMENT */))
            ])
          ])
        ], 8 /* PROPS */, ["onClick"]))
      : _createCommentVNode("v-if", true)
  ], 40 /* PROPS, NEED_HYDRATION */, ["onKeydown"]))
}})(),
    setup(p,{emit}) {
      emit('layout',{maxWidth:'72rem'})
      const api=p.api, data=ref(null), page=ref(1), total=ref(0), rows=ref([])
      const section=ref('issues'), state=ref(''), query=ref(''), posters=ref(false)
      const chosen=ref([]), modal=ref(null), number=ref(''), loading=ref(false), error=ref(''), submitting=ref(false)
      const previewing=ref(false), plan=ref(null)
      const reasons={not_free:'非免费',no_number:'无番号',seeders:'做种不足',size:'超体积',no_sub:'无中字',dup:'重复或下载中',space:'预留空间不足',review:'版本需复核',handled:'已有升级记录'}
      const phases={submitted:'已提交，等待下载或整理',duplicate:'已跳过重复种子',switching:'复核原播放路径',staging:'准备新版',verify:'等待核验',archiving:'处理旧版',done:'已完成',review:'需复核'}
      async function previewLtx(){
        if(previewing.value)return
        previewing.value=true
        try{plan.value=unwrap(await api.get(root+'mteam_preview',{feedback:'silent'}))}
        catch{plan.value={error:'预览失败，请检查站点和下载器'}}
        finally{previewing.value=false}
      }
      const notice=ref(''),updated=ref('—')
      const tabs=[['issues','待处理'],['history','入库记录'],['services','服务状态'],['report','维护结果'],['replacements','替换记录'],['ltx','馒头预览']]
      const filters=computed(()=>section.value==='issues'?
        [['','全部状态'],['number','需改番号'],['no_meta','未找到资料'],['network','来源异常'],['manual','手动重试'],['scheduled','已安排']]:
        [['','全部记录'],['today','今日成功'],['成功','整理成功'],['missing','附件缺失'],['complete','附件齐全'],['失败','失败'],['跳过','跳过']])
      const actions={dismiss:'删除待处理记录',cancelOffline:'取消 115 批量离线任务',retry:'手动重试',correct:'修正并重试',review:'标记已复核',repair:'补缺失附件',subtitle:'只补字幕',audit:'检查附件',translate:'重新翻译',poster:'更换封面',rescrape:'重新刮削'}
      const hints={
        qb_timeout:'尚未确认整理结果，可能仍在排队或上传。成功入库后自动移除。',qb_review:'请核对文件清单、番号和分盘。',qb_failed:'整理未完成，请检查来源和目标。',
        number:'未识别出有效番号，请核对文件名并填写正确番号。',
        network:'连接或刮削源异常。首次失败后最多自动重试两次，分别等待 5 和 10 分钟。手动重试只执行一次。',
        no_meta:'未匹配到资料，已停止自动重试。可修改番号或在资料上线后手动重试。',
        verify:'转存结果尚未核实，请核对两端文件和大小后再确认。',
        conflict:'目标已有文件，请核对版本和文件大小，避免覆盖。',
        subtitle:'请核对字幕是否已正确匹配和转存。'
      }
      const details={
        dismiss:'删除所选记录并取消尚未执行的 115 重试。默认保留所有文件，已在执行的任务不会中断。',
        retry:'用原文件重试。已上传的视频优先补齐缺失项，成功后按设置延迟清理 qB。115 转存由监控接手，字幕只补缺失项。已成功或执行中的任务不会重复提交。',correct:'修改本条识别结果，不更改源文件名。下一轮 115 监控时处理。',
        review:'请先核对来源和目标。确认后从待处理列表移除，保留文件，不再自动处理这条记录。',
        audit:'只读取视频、封面、NFO 和外置字幕的状态，不修改文件。',
        repair:'仅补缺失的 NFO、封面和外置字幕，保留现有文件。',subtitle:'已有匹配的外挂字幕时自动跳过，不修改其他附件。',
        translate:'使用已保存的翻译设置重新生成 NFO。原 NFO 保留为 .bak。',
        rescrape:'重新获取在线资料并更新 NFO。原 NFO 保留为 .bak，不移动视频。',
        poster:'重新获取在线封面并按当前角标设置生成海报。原海报保留为 .bak。'
      }
      const services=computed(()=>{
        const d=data.value
        if(!d) return []
        const now=Date.now()/1000
        const list=d.sites.map(site=>{
          const s=d.sources[site]||{}
          return {name:site,state:s.until_ts>now?'冷却中':s.calls?'已启用':'暂无记录',
            text:s.calls?'命中 '+s.hits+' / '+s.calls+' · 异常 '+s.errors+' · 平均 '+(s.elapsed/s.calls).toFixed(2)+' 秒':'尚无请求统计',
            until:s.until_ts,probe:site}
        })
        return [{name:'馒头搜索',state:d.cooldown.until>now?'冷却中':d.mteam?'已启用':'未启用',text:d.cooldown.page?'限流于第 '+d.cooldown.page+' 页':'按计划搜索',until:d.cooldown.until},
          {name:'AI 翻译',state:d.ai_until>now?'冷却中':d.provider==='off'?'未启用':'已配置',text:(d.mac_managed?'Sakura · Mac 按需启动':d.provider)+' · 词典'+(d.dict_ready?'就绪':'未就绪'),until:d.ai_until,probe:'ai'},
          {name:'115 转存',state:d.monitor?'已启用':'未启用',text:'待补传 '+d.pending+' 个目录',probe:'115'},
          {name:'qB 清理',state:d.cleanup?'已启用':'未启用',text:'待复核 '+d.review+' 条',probe:'qb'},...list]
      })
      const filteredServices=computed(()=>services.value.filter(s=>
        s.name.toLowerCase().includes(query.value.trim().toLowerCase()) &&
        (!state.value||(state.value==='cooling'?s.state==='冷却中':s.state!=='未启用'))))
      const cards=computed(()=>{
        const d=data.value
        return d?[
          ['今日入库',d.stats.today_ok,'累计 '+d.stats.total_ok.toLocaleString('zh-CN')+' 部','history','today','ok','film'],
          ['待处理',d.issue_total,'失败记录与手动重试','issues','','warn','pending'],
          ['附件缺失',d.checked?d.missing:'—',d.checked?'已检查 '+d.checked+' 条':'尚未检查','history','missing','blue','folder'],
          ['服务冷却',services.value.filter(s=>s.state==='冷却中').length,'共 '+services.value.length+' 项服务','services','cooling','blue','pulse']
        ]:[]
      })
      const tasks=computed(()=>data.value?.report||{})
      const bo=computed(()=>data.value?.offline||{})
      const canRetry=r=>['network','no_meta','conflict','verify','subtitle','qb_timeout','qb_failed','qb_review'].includes(r.reason)&&r.retry_at!==0&&!r.inflight
      const canCorrect=r=>['network','no_meta','number'].includes(r.reason)&&r.retry_at!==0&&!r.inflight
      const eligible=computed(()=>rows.value.filter(r=>section.value==='issues'||r.status==='成功'))
      const checked=computed(()=>eligible.value.filter(r=>chosen.value.includes(r.id)))
      const retryable=computed(()=>checked.value.filter(canRetry))
      const localIssue=r=>r.reason?.startsWith('qb_')
      const canDeleteFile=r=>!r.inflight&&r.retry_at!==0&&['number','no_meta','network','conflict','qb_failed'].includes(r.reason)
      const busy=computed(()=>data.value?.busy||submitting.value)
      const missing=r=>['nfo','poster','subtitle'].filter(k=>r[k]===false).map(k=>({nfo:'NFO',poster:'封面',subtitle:'字幕'})[k]).join('、')
      const reportLine=r=>r.error || (r.written?.length?'已写入 '+r.written.join('、'):r.video===false?'视频缺失':missing(r)?'缺少 '+missing(r):r.video?'附件齐全':'')
      let seq=0, timer, debounce, closed=false
      async function loadRows() {
        const token=++seq
        chosen.value=[]
        loading.value=false
        if(!['issues','history'].includes(section.value))return
        loading.value=true
        try {
          const res=unwrap(await api.get(root+'feed',{params:{section:section.value,query:query.value,state:state.value,page:page.value,limit:12}}))
          if(token!==seq)return
          rows.value=res.items;total.value=res.total;page.value=res.page
        } catch {if(token===seq){rows.value=[];total.value=0;error.value='记录加载失败，请刷新'}}
        finally{if(token===seq)loading.value=false}
      }
      function go(tab,filter=''){
        clearTimeout(debounce)
        section.value=tab;state.value=filter;page.value=1;query.value='';rows.value=[];total.value=0;loadRows()
      }
      function search(ms=0){clearTimeout(debounce);++seq;chosen.value=[];loading.value=true;page.value=1;debounce=setTimeout(loadRows,ms)}
      function next(n){page.value+=n;loadRows()}
      let request=0
      async function refresh(full=true) {
        const token=++request
        clearTimeout(timer)
        try {
          const info=unwrap(await api.get(root+'overview'))
          if(closed||token!==request)return
          const finished=data.value?.busy&&!info.busy
          if(data.value?.offline?.cancelling && !info.offline.cancelling)
            notice.value=info.offline.queue_id===data.value.offline.queue_id?'任务已停止，归档失败，请重新取消':'已取消离线任务，队列和断点已备份'
          data.value=info;error.value='';updated.value=new Date().toLocaleTimeString('zh-CN',{hour12:false})
          if(full||finished||(section.value==='issues'&&rows.value.some(r=>r.inflight)&&!chosen.value.length&&!modal.value))await loadRows()
          if(!closed&&token===request&&(info.busy||(info.subtitle_prefetch && info.subtitle_prefetch.state!=='idle')||rows.value.some(r=>r.inflight)||info.manual?.running||info.offline.cancelling||info.offline.running||info.retranslate?.running))
            timer=setTimeout(()=>refresh(false),(info.busy||info.offline.cancelling)?1500:8000)
        } catch {error.value='读取插件状态失败，请刷新重试'}
      }
      let priorFocus
      watch(modal,dialog=>Vue.nextTick(()=>{
        if(dialog)document.querySelector('.jo .jo-modal input,.jo .jo-modal button')?.focus()
        else if(priorFocus?.isConnected)priorFocus.focus()
      }))
      function open(action,items=[],before=0){
        if(!modal.value)priorFocus=document.activeElement
        number.value=items[0]?.corrected||''
        modal.value={action,items,before,files:false,row:items[0],offline:bo.value}
      }
      async function cancelOffline(){
        if(submitting.value)return
        const dialog=modal.value
        submitting.value=true
        try {
          const res=unwrap(await api.post(root+'cancel_offline',null,{params:{queue_id:dialog.offline.queue_id}}))
          if(!res?.success){dialog.error=res?.message||'取消失败，请刷新后再试';return}
          modal.value=null
          notice.value=res.pending?'正在停止当前批次…':'已取消离线任务，队列和断点已备份'
          await refresh(false)
          if(res.pending && !error.value && !bo.value.cancelling)
            notice.value=bo.value.queue_id===dialog.offline.queue_id?'归档失败，请重新取消':'已取消离线任务，队列和断点已备份'
        } catch {dialog.error='请求未确认，请关闭提示并刷新查看任务状态'}
        finally{submitting.value=false}
      }
      async function dismiss(dialog){
        const items=dialog.items
        const files=dialog.files
        const groups=files?items.map(r=>[r]):[items]
        const failed=[]
        let removed=0
        submitting.value=true
        try{
          for(const group of groups){
            const params={action:files?'delete_source':'dismiss',ids:group.map(r=>r.id).join(','),stamps:group.map(r=>r.stamp).join(',')}
            try{
              const res=unwrap(await api.post(root+'maintenance',null,{params}))
              if(res?.success&&res.removed===group.length)removed+=res.removed
              else failed.push({row:group[0],reason:res?.message||'记录已变化，请刷新核对'})
            }catch{
              failed.push({row:group[0],reason:'未确认操作结果，已停止后续删除，请刷新核对'})
              break
            }
          }
          notice.value='已删除 '+removed+' 条记录'+(files?'及对应源文件':'，保留源文件')
          if(failed.length)modal.value={action:'dismiss',results:failed,items:[],summary:notice.value}
          else modal.value=null
          await refresh()
        }finally{submitting.value=false}
      }
      async function retry(items){
        submitting.value=true
        const results=[]
        try{
          for (const row of items){
            try{
              const params={action:'manual_retry',ids:String(row.id),stamps:row.stamp}
              const res=unwrap(await api.post(root+'maintenance',null,{params}))
              results.push({row,ok:!!res?.success,reason:res?.message||'未收到处理结果'})
            }catch{
              results.push({row,ok:false,reason:'请求未确认，已停止提交后续项目。请刷新后查看。'})
              break
            }
          }
          const summary='手动重试 · 已处理 '+results.filter(x=>x.ok).length+' / '+items.length+' 条'
          notice.value=summary
          modal.value={action:'retry',items:[],results,summary}
          await refresh()
        }finally{submitting.value=false}
      }
      async function submit(){
        if(busy.value||!data.value.enabled)return
        if(modal.value.action==='retry')return retry(modal.value.items)
        if(modal.value.action==='dismiss')return dismiss(modal.value)
        const {action,items,before}=modal.value
        const params={action:action==='correct'?'retry':action,ids:items.map(r=>r.id).join(','),before,limit:12}
        if(action==='correct'){
          params.number=number.value.trim().toUpperCase()
          if(!params.number){modal.value.error='请填写番号';return}
        }
        submitting.value=true
        try {
          const res=unwrap(await api.post(root+'maintenance',null,{params}))
          if(!res?.success){modal.value.error=res?.message||'任务未提交';return}
          modal.value=null
          if(!['correct','retry','review'].includes(action))go('report')
          await refresh()
        } catch {if(modal.value)modal.value.error='请求未确认，请刷新后检查执行状态'}
        finally{submitting.value=false}
      }
      function all(){chosen.value=checked.value.length===eligible.value.length?[]:eligible.value.map(r=>r.id)}
      onMounted(async()=>{await refresh();if(data.value&&!data.value.issue_total)go('history')})
      onUnmounted(()=>{closed=true;clearTimeout(timer);clearTimeout(debounce)})
      return {plan,previewing,reasons,phases,previewLtx,data,section,query,state,posters,chosen,loading,busy,modal,number,error,submitting,tabs,filters,actions,details,
        cards,hints,filteredServices,bo,rows,checked,eligible,canRetry,canCorrect,retryable,localIssue,canDeleteFile,reportLine,missing,tasks,when,short,page,total,
        refresh,go,search,next,open,submit,all,root,notice,updated,cancelOffline,...testTools(api)}
    }
  }
    const preview = (model, sample) => (() => { try { const s = sample; const m = model || {}; const san = (v, mx=80) => {   let x = String(v || '').replace(/[\\/:*?"<>|\r\n\t]+/g, ' ').replace(/\s+/g, ' ').replace(/^[ .]+|[ .]+$/g, '');   if (mx > 0 && x.length > mx) x = x.slice(0, mx).replace(/^[ .]+|[ .]+$/g, '');   return x; }; const unk = san(m.unknown_actor || '佚名', 40) || '佚名'; const mlbl = san(m.multi_actor_label || '多人合演', 40) || '多人合演'; const rawThr = m.multi_actor_threshold; const parsedThr = parseInt(rawThr, 10); const thr = (rawThr === undefined || rawThr === null || rawThr === '' || Number.isNaN(parsedThr)) ? 3 : Math.max(0, parsedThr); const names = []; for (const a of s.actors) { const nm = san(a, 60); if (nm && !names.includes(nm)) names.push(nm); } const actor = !names.length ? unk : (thr > 0 && names.length > thr ? mlbl : names[0]); const actors = !names.length ? unk : (san(names.slice(0, 3).join(', '), 80) || names[0]); const ps = m.preserve_suffix !== false; const stemRaw = ps ? (s.num + s.suf) : s.num; const sufRaw = ps ? s.suf : ''; const ctx = {   number: san(s.num, 50) || s.num,   stem: san(stemRaw, 80) || s.num,   suffix: san(sufRaw, 40),   part: '',   actor: actor,   actors: actors,   title: san(s.title, 80) || s.num,   original_title: san(s.orig, 80) || s.num,   year: san(s.year || '未知年份', 10),   date: san(s.date || '未知日期', 20),   studio: san(s.studio || '未知厂商', 50) || '未知厂商',   maker: san(s.studio || '未知厂商', 50) || '未知厂商',   label: san(s.label || '未知厂牌', 50),   series: san(s.series || '无系列', 50),   brand: san(s.brand || s.studio || '其他', 50) }; const exp = (tpl, isDir) => {   const raw = String(tpl || '').trim();   if (!raw) return isDir ? ctx.number : ctx.stem;   const out = raw.replace(/\{([a-z_]+)\}/g, (_, k) => ctx[k] !== undefined ? ctx[k] : '');   if (isDir) {     const segs = out.replace(/\\/g, '/').split('/').map(p => san(p, 100)).filter(p => p && p !== '.' && p !== '..');     return segs.length ? segs.join('/') : ctx.number;   }   const cf = san(out, 120);   return (cf && cf !== '.' && cf !== '..') ? cf : ctx.stem; }; let base = '/' + String(m.target_115_root || '/媒体库/小姐姐/岛国AV/有码').trim().replace(/^\/+|\/+$/g, ''); const rules = String(m.routing_rules || '').split(/\r?\n/); const alias = { '流出': 'leak', '无码': 'uncensored', '無碼': 'uncensored', '破解': 'cracked', '中字': 'chinese', 'sub': 'chinese', '素人': 'amateur', '国产': 'domestic', '國產': 'domestic' }; for (const ln of rules) {   const l = ln.trim();   if (!l || l.startsWith('#')) continue;   const sp = l.includes('=>') ? l.split('=>') : (l.includes('=') ? l.split('=') : null);   if (!sp || sp.length < 2) continue;   const cTokens = sp[0].trim().toLowerCase().replace(/,/g, '|').split('|').map(x => alias[x.trim()] || x.trim()).filter(Boolean);   if (cTokens.some(t => s.conds.includes(t))) {     const tgt = sp.slice(1).join('=').trim().replace(/\{([a-z_]+)\}/g, (_, k) => ctx[k] !== undefined ? ctx[k] : '');     const bSegs = tgt.split('/').map(p => san(p, 80)).filter(p => p && p !== '.' && p !== '..');     if (bSegs.length) base = '/' + bSegs.join('/');     break;   } } const relFolder = exp(m.folder_template || '{number}', true); const fileStem = exp(m.file_template || '{stem}', false); if (s.sidecars) return fileStem + '.nfo  |  ' + fileStem + '-poster.jpg  |  ' + fileStem + '-fanart.jpg  |  ' + fileStem + '.chs.srt'; return base + '/' + relFolder + '/' + fileStem + '.mp4'; } catch (e) { return '预览计算异常: ' + e.message; } })()

  const groups=[
    ['基础设置','tune',['base','naming']],
    ['入库管理','ingest',['ingest']],
    ['刮削管理','translate',['scrape_ai']],
    ['媒体美化','artwork',['artwork_sub']],
    ['自动任务','calendar',['mteam','offline','external']],
    ['实用工具','tools',['tools']]
  ]
  const names={base:'常规',naming:'输出命名',ingest:'入库管理',scrape_ai:'刮削与翻译',artwork_sub:'封面与字幕',mteam:'馒头与删种',offline:'115 批量离线',external:'外部联动',tools:'手动工具'}
  const basic={
    base:['enabled','target_115_root','dest_on_exists','dest_replace_dirs','replace_delete_verified','preserve_suffix','mirror_local_media','use_mp_proxy'],
    ingest:['target_storage','cloud115_same_account','qb_downloaders','watch_local_dirs','local_transfer_mode','local_watch_enabled','cloud115_watch_dirs','cloud115_enabled','cloud115_mode','cloud115_clean_empty'],
    scrape_ai:['ai_provider','sakura_worker','ai_model','ai_api_key','ai_base_url','plot_translate_mode','dict_pack_enabled'],
    mteam:['mteam_enabled','mteam_min_free_gb','mteam_keyword','mteam_interval','mteam_batch_limit','mteam_only_free','qb_limit_115_upload','qb_auto_delete_enabled','qb_auto_delete_delay'],
    external:['emby_refresh_enabled','webhook_url','tg_bot_enabled','tg_bot_token','tg_bot_chat_ids'],
    tools:['manual_rescrape_dir','manual_rescrape_number','manual_rescrape_in_place','manual_rescrape_refresh_artwork','manual_rescrape_on_exists','manual_rescrape_run_once','maintenance_action','maintenance_ids','maintenance_number','maintenance_before','maintenance_run','quota_alert','quota_resume','daily_summary']
  }
  const flatten = nodes => (nodes||[]).flatMap(n=>[n,...flatten(n.content)])
  const Config={
    props,emits,components:{Style,Picture,Glyph},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, createElementVNode: _createElementVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, toDisplayString: _toDisplayString, createTextVNode: _createTextVNode, normalizeClass: _normalizeClass, createCommentVNode: _createCommentVNode, vModelText: _vModelText, withModifiers: _withModifiers, withKeys: _withKeys, withDirectives: _withDirectives, renderList: _renderList, Fragment: _Fragment, vShow: _vShow, resolveDynamicComponent: _resolveDynamicComponent, createBlock: _createBlock } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")

  return (_openBlock(), _createElementBlock("div", { class: "jo jo-config" }, [
    _createVNode(_component_Style),
    _createElementVNode("header", null, [
      _createElementVNode("div", { class: "jo-title" }, [
        (_openBlock(), _createElementBlock("svg", {
          xmlns: "http://www.w3.org/2000/svg",
          viewBox: "0 0 128 128",
          width: "512",
          height: "512",
          fill: "none",
          "aria-hidden": "true",
          class: "jo-logo"
        }, [
          _createElementVNode("defs", null, [
            _createElementVNode("linearGradient", {
              id: "jo-shell",
              x1: ".1",
              y1: ".05",
              x2: ".84",
              y2: "1"
            }, [
              _createElementVNode("stop", { "stop-color": "#217572" }),
              _createElementVNode("stop", {
                offset: ".53",
                "stop-color": "#123d4e"
              }),
              _createElementVNode("stop", {
                offset: "1",
                "stop-color": "#0d2236"
              })
            ]),
            _createElementVNode("linearGradient", {
              id: "jo-jade",
              x1: "0",
              y1: "0",
              x2: "1",
              y2: ".9"
            }, [
              _createElementVNode("stop", { "stop-color": "#9effdf" }),
              _createElementVNode("stop", {
                offset: "1",
                "stop-color": "#27c7ac"
              })
            ]),
            _createElementVNode("linearGradient", {
              id: "jo-ice",
              x1: ".2",
              y1: ".1",
              x2: ".7",
              y2: "1"
            }, [
              _createElementVNode("stop", { "stop-color": "#fff" }),
              _createElementVNode("stop", {
                offset: "1",
                "stop-color": "#d1f6ee"
              })
            ])
          ]),
          _createElementVNode("rect", {
            x: "1",
            y: "1",
            width: "126",
            height: "126",
            rx: "31",
            fill: "url(#jo-shell)"
          }),
          _createElementVNode("rect", {
            x: "2",
            y: "2",
            width: "124",
            height: "124",
            rx: "30",
            stroke: "#afffe5",
            "stroke-opacity": ".18",
            "stroke-width": "2"
          }),
          _createElementVNode("path", {
            d: "M21 55h86v37q0 13-13 13H34q-13 0-13-13Z",
            fill: "#081929",
            opacity: ".4",
            transform: "translate(0 4)"
          }),
          _createElementVNode("path", {
            d: "M21 55h86v37q0 13-13 13H34q-13 0-13-13Z",
            fill: "url(#jo-ice)"
          }),
          _createElementVNode("path", {
            d: "M55 69q0-4 4-2l19 11q4 2 0 4L59 93q-4 2-4-2Z",
            fill: "#135264"
          }),
          _createElementVNode("g", { transform: "translate(21 49) rotate(-13)" }, [
            _createElementVNode("path", {
              d: "M0 0v-8q0-9 9-9h67q9 0 9 9v8Z",
              fill: "url(#jo-jade)"
            }),
            _createElementVNode("path", {
              d: "M13-17h11L34 0H23Zm22 0h11L56 0H45Zm22 0h11L78 0H67Z",
              fill: "#143e4c"
            })
          ]),
          _createElementVNode("path", {
            d: "M0-13Q1-2 12 0Q1 2 0 13Q-2 2-12 0Q-2-2 0-13",
            fill: "#98ffdc",
            transform: "translate(97 47)"
          })
        ])),
        _createElementVNode("div", null, [
          _createTextVNode("刮削设置"),
          _createElementVNode("small", null, "番号刮削助手 · " + _toDisplayString(_ctx.model.enabled?'已开启':'已关闭'), 1 /* TEXT */)
        ])
      ]),
      _createElementVNode("div", { class: "jo-actions" }, [
        _createElementVNode("div", { class: "jo-segment" }, [
          _createElementVNode("button", {
            class: _normalizeClass({active:!_ctx.advanced}),
            onClick: $event => (_ctx.advanced=false)
          }, "基础", 10 /* CLASS, PROPS */, ["onClick"]),
          _createElementVNode("button", {
            class: _normalizeClass({active:_ctx.advanced}),
            onClick: $event => (_ctx.advanced=true)
          }, "高级", 10 /* CLASS, PROPS */, ["onClick"])
        ])
      ]),
      _createElementVNode("button", {
        class: "jo-close",
        "aria-label": "关闭设置",
        title: "关闭",
        onClick: $event => (_ctx.$emit('close'))
      }, [
        _createVNode(_component_Glyph, { name: "close" })
      ], 8 /* PROPS */, ["onClick"])
    ]),
    _createElementVNode("div", {
      class: "jo-main",
      ref: "main"
    }, [
      (_ctx.loading)
        ? (_openBlock(), _createElementBlock("p", { key: 0 }, "正在加载设置…"))
        : _createCommentVNode("v-if", true),
      (_ctx.error)
        ? (_openBlock(), _createElementBlock("p", { key: 1 }, [
            _createTextVNode(_toDisplayString(_ctx.error) + " ", 1 /* TEXT */),
            _createElementVNode("button", { onClick: _ctx.init }, "重试", 8 /* PROPS */, ["onClick"])
          ]))
        : _createCommentVNode("v-if", true),
      (_ctx.saveError)
        ? (_openBlock(), _createElementBlock("p", {
            key: 2,
            class: "warn",
            role: "alert"
          }, _toDisplayString(_ctx.saveError), 1 /* TEXT */))
        : _createCommentVNode("v-if", true),
      (_ctx.ready)
        ? (_openBlock(), _createElementBlock("div", {
            key: 3,
            class: "jo-layout"
          }, [
            _createElementVNode("div", { class: "jo-config-tools" }, [
              _createElementVNode("label", { class: "jo-find" }, [
                _createVNode(_component_Glyph, { name: "search" }),
                _withDirectives(_createElementVNode("input", {
                  type: "search",
                  "aria-label": "搜索设置",
                  "onUpdate:modelValue": $event => ((_ctx.keyword) = $event),
                  placeholder: "搜索设置，如角标、字幕、115",
                  onKeydown: _withKeys(_withModifiers($event => (_ctx.keyword=''), ["stop"]), ["esc"])
                }, null, 40 /* PROPS, NEED_HYDRATION */, ["onUpdate:modelValue", "onKeydown"]), [
                  [_vModelText, _ctx.keyword]
                ])
              ]),
              (_ctx.keyword.trim())
                ? (_openBlock(), _createElementBlock("small", {
                    key: 0,
                    role: "status"
                  }, "找到 " + _toDisplayString(_ctx.matches.length) + " 项设置", 1 /* TEXT */))
                : (_openBlock(), _createElementBlock("small", { key: 1 }, _toDisplayString(_ctx.advanced?'显示全部设置':'常用设置优先') + " · 修改后点击保存", 1 /* TEXT */))
            ]),
            (_ctx.keyword.trim())
              ? (_openBlock(), _createElementBlock("div", {
                  key: 0,
                  class: "jo-hits"
                }, [
                  (!_ctx.matches.length)
                    ? (_openBlock(), _createElementBlock("p", {
                        key: 0,
                        class: "jo-empty"
                      }, "没有匹配的设置，试试其他关键词。"))
                    : _createCommentVNode("v-if", true),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.matches, (hit) => {
                    return (_openBlock(), _createElementBlock("button", {
                      key: hit.key,
                      onClick: $event => (_ctx.jump(hit))
                    }, [
                      _createElementVNode("strong", null, _toDisplayString(hit.label), 1 /* TEXT */),
                      _createElementVNode("small", null, _toDisplayString(_ctx.groups[hit.i][0]) + " · " + _toDisplayString(_ctx.names[hit.sub]) + "　›", 1 /* TEXT */)
                    ], 8 /* PROPS */, ["onClick"]))
                  }), 128 /* KEYED_FRAGMENT */))
                ]))
              : _createCommentVNode("v-if", true),
            _withDirectives(_createElementVNode("aside", { class: "jo-menu" }, [
              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.groups, (g, i) => {
                return (_openBlock(), _createElementBlock("button", {
                  key: g[0],
                  onClick: $event => (_ctx.select(i)),
                  class: _normalizeClass({active:_ctx.group===i})
                }, [
                  _createVNode(_component_Glyph, {
                    name: g[1]
                  }, null, 8 /* PROPS */, ["name"]),
                  _createTextVNode(" " + _toDisplayString(g[0]), 1 /* TEXT */)
                ], 10 /* CLASS, PROPS */, ["onClick"]))
              }), 128 /* KEYED_FRAGMENT */))
            ], 512 /* NEED_PATCH */), [
              [_vShow, !_ctx.keyword.trim()]
            ]),
            _withDirectives((_openBlock(), _createElementBlock("div", {
              class: "jo-fields",
              key: _ctx.sub
            }, [
              (_ctx.groups[_ctx.group][2].length>1)
                ? (_openBlock(), _createElementBlock("nav", { key: 0 }, [
                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.groups[_ctx.group][2], (s) => {
                      return (_openBlock(), _createElementBlock("button", {
                        class: _normalizeClass({active:s===_ctx.sub}),
                        onClick: $event => (_ctx.select(_ctx.group,s))
                      }, _toDisplayString(_ctx.names[s]), 11 /* TEXT, CLASS, PROPS */, ["onClick"]))
                    }), 256 /* UNKEYED_FRAGMENT */))
                  ]))
                : _createCommentVNode("v-if", true),
              (['ingest','scrape_ai','offline'].includes(_ctx.sub))
                ? (_openBlock(), _createElementBlock("div", {
                    key: 1,
                    class: "jo-tools"
                  }, [
                    _createElementVNode("small", null, "使用已保存的设置检测"),
                    _createElementVNode("div", { class: "jo-actions" }, [
                      (_ctx.sub==='ingest')
                        ? (_openBlock(), _createElementBlock("button", {
                            key: 0,
                            class: "jo-link",
                            disabled: _ctx.checking,
                            onClick: $event => (_ctx.test(['qb']))
                          }, "测试 qB", 8 /* PROPS */, ["disabled", "onClick"]))
                        : _createCommentVNode("v-if", true),
                      (_ctx.sub!=='scrape_ai')
                        ? (_openBlock(), _createElementBlock("button", {
                            key: 1,
                            class: "jo-link",
                            disabled: _ctx.checking,
                            onClick: $event => (_ctx.test(['115']))
                          }, "验证 115 与额度", 8 /* PROPS */, ["disabled", "onClick"]))
                        : _createCommentVNode("v-if", true),
                      (_ctx.sub==='scrape_ai')
                        ? (_openBlock(), _createElementBlock("button", {
                            key: 2,
                            class: "jo-link",
                            disabled: _ctx.checking,
                            onClick: $event => (_ctx.test(['ai']))
                          }, "测试翻译", 8 /* PROPS */, ["disabled", "onClick"]))
                        : _createCommentVNode("v-if", true),
                      (_ctx.sub==='scrape_ai')
                        ? (_openBlock(), _createElementBlock("button", {
                            key: 3,
                            class: "jo-link",
                            disabled: _ctx.checking||!_ctx.sources.length,
                            onClick: $event => (_ctx.test(_ctx.sources))
                          }, "检测刮削源", 8 /* PROPS */, ["disabled", "onClick"]))
                        : _createCommentVNode("v-if", true)
                    ])
                  ]))
                : _createCommentVNode("v-if", true),
              (_ctx.results.length||_ctx.checking)
                ? (_openBlock(), _createElementBlock("div", {
                    key: 2,
                    class: "jo-note"
                  }, [
                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.results, (line) => {
                      return (_openBlock(), _createElementBlock("div", null, _toDisplayString(line), 1 /* TEXT */))
                    }), 256 /* UNKEYED_FRAGMENT */)),
                    _createTextVNode(_toDisplayString(_ctx.checking?'检测中…':''), 1 /* TEXT */)
                  ]))
                : _createCommentVNode("v-if", true),
              _createElementVNode("div", { class: "jo-form" }, [
                (_openBlock(), _createBlock(_resolveDynamicComponent(_ctx.Fields), {
                  key: String(_ctx.advanced)
                }))
              ]),
              (!_ctx.advanced&&_ctx.basic[_ctx.sub])
                ? (_openBlock(), _createElementBlock("button", {
                    key: 3,
                    class: "jo-link",
                    onClick: $event => (_ctx.advanced=true)
                  }, "查看本组全部设置", 8 /* PROPS */, ["onClick"]))
                : _createCommentVNode("v-if", true)
            ])), [
              [_vShow, !_ctx.keyword.trim()]
            ])
          ]))
        : _createCommentVNode("v-if", true)
    ], 512 /* NEED_PATCH */),
    _createElementVNode("footer", null, [
      (_ctx.show_switch!==false)
        ? (_openBlock(), _createElementBlock("button", {
            key: 0,
            onClick: $event => (_ctx.$emit('switch'))
          }, "查看数据", 8 /* PROPS */, ["onClick"]))
        : _createCommentVNode("v-if", true),
      (_ctx.actions.length)
        ? (_openBlock(), _createElementBlock("small", { key: 1 }, "含 " + _toDisplayString(_ctx.actions.length) + " 项待确认操作", 1 /* TEXT */))
        : _createCommentVNode("v-if", true),
      _createElementVNode("button", {
        class: "jo-primary",
        disabled: !_ctx.ready||_ctx.uploading,
        onClick: _ctx.save
      }, "保存设置", 8 /* PROPS */, ["disabled", "onClick"])
    ]),
    (_ctx.confirming)
      ? (_openBlock(), _createElementBlock("div", {
          key: 0,
          class: "jo-shade"
        }, [
          _createElementVNode("div", {
            class: "jo-modal jo-body",
            role: "dialog"
          }, [
            _createElementVNode("b", null, "保存时还会执行以下操作"),
            _createElementVNode("aside", null, [
              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.actions, (a) => {
                return (_openBlock(), _createElementBlock("p", null, _toDisplayString(a), 1 /* TEXT */))
              }), 256 /* UNKEYED_FRAGMENT */))
            ]),
            _createElementVNode("div", { class: "jo-actions" }, [
              _createElementVNode("button", {
                onClick: $event => (_ctx.confirming=false)
              }, "返回", 8 /* PROPS */, ["onClick"]),
              _createElementVNode("button", {
                class: "jo-primary",
                onClick: _ctx.save
              }, "保存并执行", 8 /* PROPS */, ["onClick"])
            ])
          ])
        ]))
      : _createCommentVNode("v-if", true)
  ]))
}})(),
    setup(p,{emit}){
      emit('layout',{maxWidth:'64rem'})
      const model=reactive(JSON.parse(JSON.stringify(p.initialConfig||{})))
      const mappings=ref([])
      const tabs=ref({}), group=ref(0), sub=ref('base'), advanced=ref(false), loading=ref(true)
      const error=ref(''), saveError=ref(''), ready=ref(false), uploading=ref(false), confirming=ref(false)
      const checks=testTools(p.api)
      async function init(){
        loading.value=true;error.value='';saveError.value=''
        try{
          const result=unwrap(await p.api.get('plugin/form/'+p.pluginId))
          if(!result?.conf || !result?.model)throw Error()
          const windows=flatten(result.conf).filter(n=>n.component==='VWindowItem')
          for(const w of windows)tabs.value[w.props.value.replace(/_tab$/,'')]=w.content
          if(!Object.keys(names).every(k=>tabs.value[k]?.length))throw Error()
          for(const [k,v] of Object.entries(result.model)){
            if(!Object.hasOwn(model,k))model[k]=v&&typeof v==='object'?JSON.parse(JSON.stringify(v)):v
          }
          mappings.value=String(model.dest_replace_dirs??model.mteam_ltx_dirs??result.model.dest_replace_dirs??'').split('\n').filter(x=>x.trim()).map(x=>x.split('=>').map(v=>v.trim()))
          ready.value=true
        }catch{error.value='设置加载不完整，已阻止保存。请刷新后重试。'}
        finally{loading.value=false}
      }
      onMounted(init)
      const sources=computed(()=>Object.keys(model).filter(k=>k.startsWith('src_') && model[k]).map(k=>k.slice(4)))
      const main=ref(null),keyword=ref(''), highlight=ref('')
      const matches=computed(()=>{
        const q=keyword.value.trim().toLowerCase()
        if(!q)return []
        const found=new Map()
        function visit(nodes,i,sub,panel){
          for(const node of nodes||[]){
            const key=node.props?.model, label=node.props?.label
            if(label && key && !key.startsWith('_') && [label,key,names[sub],groups[i][0]].some(s=>s.toLowerCase().includes(q))){
              found.set(key,{key,label,i,sub,panel})
            }
            if(node.component==='VExpansionPanels'){
              node.content.forEach((child,index)=>visit(child.content,i,sub,{key,index}))
            }else visit(node.content,i,sub,panel)
          }
        }
        groups.forEach((g,i)=>g[2].forEach(sub=>visit(tabs.value[sub],i,sub)))
        return [...found.values()]
      })
      async function jump(hit){
        keyword.value=''
        select(hit.i,hit.sub)
        advanced.value=true
        if(hit.panel){
          const {key,index}=hit.panel
          model[key]=[...new Set([...(Array.isArray(model[key])?model[key]:[]),index])]
        }
        highlight.value=hit.key
        await Vue.nextTick()
        requestAnimationFrame(()=>main.value?.querySelector('.jo-highlight')?.scrollIntoView({block:'center'}))
      }
      function select(i,key){
        highlight.value=''
        group.value=i;sub.value=key||groups[i][2][0];checks.results.value=[]
        main.value?.scrollTo(0,0)
      }
      const fields=computed(()=>{
        const nodes=tabs.value[sub.value]||[]
        if(advanced.value||!basic[sub.value])return nodes
        const items=flatten(nodes)
        const hidden=model.dest_on_exists!=='verified_replace'?new Set(['dest_replace_dirs','replace_delete_verified']):new Set()
        return [{component:'VRow',content:basic[sub.value].filter(k=>!hidden.has(k)||highlight.value===k).map(k=>items.find(n=>n.props?.model===k)).filter(Boolean)
          .map(n=>({component:'VCol',props:{cols:12,md:n.component==='VTextarea'?12:6},content:[n]}))}]
      })
      let upload=0
      function readFile(value){
        const id=++upload
        const file=Array.isArray(value)?value[0]:value
        model.batch_offline_upload_name='';model.batch_offline_upload_b64='';model._bo_upload_tip=''
        uploading.value=false
        if(!file)return
        if(file.size>20*1024*1024){model._bo_upload_tip='文件超过 20 MB';return}
        uploading.value=true
        const reader=new FileReader()
        reader.onload=()=>{
          if(upload!==id)return
          model.batch_offline_upload_name=file.name
          model.batch_offline_upload_b64=String(reader.result).split(',')[1]
          model._bo_upload_tip='已读取 '+file.name+'，保存后导入'
          uploading.value=false
        }
        reader.onerror=()=>{if(upload===id){uploading.value=false;model._bo_upload_tip='文件读取失败'}}
        reader.readAsDataURL(file)
      }
      function field(node){
        const attr={...node.props}
        const type=node.component
        const children=()=>node.text||node.content?.map(field)
        const key=attr.model
        if(key){
          if(highlight.value===key)attr.class=[attr.class,'jo-highlight']
          delete attr.model
          attr.modelValue=model[key]
          attr['onUpdate:modelValue']=v=>{model[key]=v}
        }
        if(!key&&node.content?.some(c=>c.props?.model==='replace_delete_verified')&&model.dest_on_exists!=='verified_replace'){
          return highlight.value==='replace_delete_verified'?h('p',{class:'jo-highlight'},'先在「自动整理目标已存在处理」中选择「同番号验证后替换」'):null
        }
        if(key==='replace_delete_verified'&&model.dest_on_exists!=='verified_replace'){
          return highlight.value===key?h('p',{class:'jo-highlight'},'先在「自动整理目标已存在处理」中选择「同番号验证后替换」'):null
        }
        if(key==='dest_replace_dirs'){
          if(model.dest_on_exists!=='verified_replace')return highlight.value===key?h('p',{class:'jo-highlight'},'先在「自动整理目标已存在处理」中选择「同番号验证后替换」'):null
          return h('div',{class:['jo-map',attr.class]},[
            h('b','自定义替换目录'),
            h('p','适用于所有自动来源，仅替换下列目录中的同番号影片。按首条匹配决定去向。填写完整路径或相对破解分区上级的目录名。LTX 新版跳过不匹配的旧字幕。需通过附件与 Emby 播放来源核验，按下方清理开关删除或归档旧版。'),
            ...mappings.value.map((pair,i)=>h('div',{class:'jo-pair',key:i},[
              ...['旧目录','新版入库目录'].map((label,j)=>h(resolveComponent('VTextField'),{
                label, density:'compact', variant:'outlined', hideDetails:true, modelValue:pair[j]||'',
                'onUpdate:modelValue':v=>{pair[j]=v||''}})),
              h('button',{type:'button',onClick:()=>mappings.value.splice(i,1)},'移除')
            ])),
            h('button',{type:'button',onClick:()=>mappings.value.push(['',''])},'＋ 添加目录规则')
          ])
        }
        if(type==='VFileInput'){
          attr['onUpdate:modelValue']=readFile
          attr.hint=model._bo_upload_tip||'上传不超过 20 MB 的 txt 或 zip'
        }
        if(type==='VCard'&&attr.onClick){
          const id=attr.onClick.match(/watermark_style = '([^']+)'/)?.[1]
          attr.onClick=()=>{if(id)model.watermark_style=id}
          attr.color=(model.watermark_style||'pill_row')===id?'primary':undefined
        }
        if(type==='VImg' && attr.src?.includes('watermark_preview')){
          const style=attr.src.match(/style=([^&]+)/)?.[1]
          const params=new URLSearchParams({style,position:model.watermark_position||'top_left',font:model.watermark_font||'pmzd',custom_font:model.watermark_custom_font||'',crack_model:model.watermark_crack_model===false?'0':'1'})
          return h(Picture,{api:p.api,url:root+'watermark_preview?'+params,alt:style})
        }
        if(type==='VAlert' && attr.type==='primary'){
          delete attr.type
          attr.color='primary'
        }
        if(type==='VAlert'&&attr.text?.startsWith('{{')){
          const payload=attr.text.match(/const s = (\{.*?\}); const m =/)
          attr.text=payload?preview(model,JSON.parse(payload[1])):'预览暂不可用'
        }
        if(type.startsWith('V')){
          const component=resolveComponent(type)
          return h(component,attr,node.content||node.text?{default:children}:undefined)
        }
        return h(type,attr,children())
      }
      const Fields=()=>fields.value.map(field)
      const actions=computed(()=>{
        const runs=flatten(Object.values(tabs.value).flat()).filter(n=>{
          const k=n.props?.model
          return k && (/(_run_once|_now)$/.test(k)||k==='maintenance_run'||k==='manual_retry_pending_uploads') && model[k]===true
        }).map(n=>n.props.label)
        if(model.batch_offline_upload_b64)runs.push('上传离线文件 '+model.batch_offline_upload_name)
        if(model.batch_offline_action && model.batch_offline_action!=='none')runs.push('115 离线队列 · '+({start:'启动',import:'导入',pause:'暂停',reset:'重置'}[model.batch_offline_action]||model.batch_offline_action))
        if(model.quota_resume&&!p.initialConfig.quota_resume)runs.push('允许自动续传之前暂停的额度任务')
        if(model.dest_on_exists==='verified_replace'&&p.initialConfig.dest_on_exists!=='verified_replace')runs.push('允许所有自动整理来源按目录规则替换同番号影片')
        if(model.dest_on_exists==='verified_replace'&&model.replace_delete_verified&&(!p.initialConfig.replace_delete_verified||p.initialConfig.dest_on_exists!=='verified_replace'))runs.push('播放来源和附件核验通过后删除旧片与旧镜像，本地旧片不可恢复')
        return runs
      })
      function save(){
        if(!ready.value||uploading.value)return
        saveError.value=''
        const pairs=mappings.value.map(p=>p.map(v=>v.trim()))
        const normalize=x=>x.replace(/\/+$/,'')
        const roots=[...new Set(pairs.flat().map(normalize))]
        const invalid=!pairs.length||pairs.some(p=>p.length!==2||p.some(v=>!normalize(v)||v.includes('=>')||v.split('/').includes('..')||v==='.'))||
          new Set(pairs.map(p=>normalize(p[0]))).size!==pairs.length||roots.some(a=>roots.some(b=>b.startsWith(a+'/')))
        if(model.dest_on_exists==='verified_replace'&&invalid){
          saveError.value='请检查替换目录，不能留空、重复、嵌套或含上级路径';confirming.value=false;return
        }
        if(!invalid)model.dest_replace_dirs=pairs.map(p=>p.join(' => ')).join('\n')
        delete model.mteam_ltx_dirs
        delete model.mteam_replace_ltx
        if(actions.value.length&&!confirming.value){confirming.value=true;return}
        confirming.value=false
        emit('save',JSON.parse(JSON.stringify(model)))
      }
      return {main,keyword,matches,jump,model,groups,sub,names,group,select,advanced,basic,Fields,loading,error,saveError,ready,init,uploading,
        confirming,save,actions,sources,...checks}
    }
  }

  return {Page,Config}
}
