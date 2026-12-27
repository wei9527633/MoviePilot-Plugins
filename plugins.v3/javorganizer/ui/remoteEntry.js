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
  const Style = () => h('style', null, ".jo {\n  --ink:rgb(var(--v-theme-on-surface,30,45,64));\n  --muted:rgba(var(--v-theme-on-surface,30,45,64),.67);\n  --paper:rgb(var(--v-theme-surface,255,255,255));\n  --line:rgba(var(--v-theme-on-surface,30,45,64),.13);\n  --wash:rgba(var(--v-theme-on-surface,30,45,64),.034);\n  --brand:rgb(var(--v-theme-primary,65,93,203));\n  --tint:rgba(var(--v-theme-primary,65,93,203),.095);\n  position:relative; background:var(--paper); color:var(--ink); font-size:14px; line-height:1.5;\n  display:flex;flex-direction:column;width:100%;max-height:90dvh;overflow:hidden;\n  container:console / inline-size; border-radius:14px; text-align:start;\n}\n.jo :is(header,footer,.jo-title,.jo-actions,.jo-tools,.jo-query,.jo-name,.jo-segment,nav) {\n  display:flex; align-items:center; gap:8px;\n}\n.jo :is(header,footer,.jo-tools) {justify-content:space-between;padding:14px 20px}\n.jo header {border-bottom:1px solid var(--line)}\n.jo footer {border-top:1px solid var(--line);padding-block:10px}\n.jo .jo-title {font-size:17px;font-weight:650;gap:12px}\n.jo .jo-title .jo-icon {width:42px;height:42px;background:var(--tint);color:var(--brand);border-radius:12px;padding:8px}\n.jo small {display:block;font-weight:400;font-size:12px;color:var(--muted)}\n.jo .jo-actions,.jo .jo-tools {flex-wrap:wrap}\n.jo .jo-actions {justify-content:flex-end}\n.jo button:not(.jo-form *) {\n  display:inline-flex;align-items:center;justify-content:center;gap:5px;min-height:34px;padding:5px 11px;\n  font:inherit;font-weight:500;border:1px solid var(--line);border-radius:8px;color:inherit;\n  background:var(--paper);cursor:pointer;transition:background .16s,border-color .16s;\n}\n.jo button:not(.jo-form *):disabled {cursor:default;opacity:.46}\n.jo button:not(.jo-form *):not(:disabled):hover {border-color:var(--brand);background:var(--tint);color:var(--brand)}\n.jo .jo-icon {width:18px;height:18px;flex:none}\n.jo button:is(.jo-link,.active) {border-color:transparent;background:var(--tint);color:var(--brand)}\n.jo button.jo-primary {background:var(--brand);color:rgb(var(--v-theme-on-primary,255,255,255))}\n.jo .jo-main {overflow:auto;overscroll-behavior:contain;background:var(--wash);padding:18px;min-height:0}\n.jo .jo-main>:not(:last-child) {margin-bottom:14px}\n.jo .jo-cards {display:grid;grid-template-columns:repeat(4,1fr);gap:12px}\n.jo .jo-cards button {display:block;text-align:left;padding:15px 17px;border-radius:12px}\n.jo .jo-cards .jo-icon {float:right;width:34px;height:34px;border-radius:10px;padding:7px;background:var(--tint);color:var(--brand)}\n.jo .jo-cards b {display:block;font-variant-numeric:tabular-nums;font-size:27px;margin:3px 0}\n.jo :is(.jo-panel,.jo-task,.jo-fields,.jo-menu) {border:1px solid var(--line);border-radius:12px;background:var(--paper);min-width:0}\n.jo .jo-task {display:grid;align-items:center;grid-template-columns:auto 1fr auto;gap:20px;padding:14px 18px}\n.jo progress {display:block;accent-color:var(--brand);height:8px;width:100%;margin-top:6px;border-radius:6px;overflow:hidden;appearance:auto}\n.jo em {display:inline-block;font-size:12px;padding:3px 8px;border-radius:8px;background:var(--tint);font-style:normal;color:var(--brand)}\n.jo :is(em.ok,.ok .jo-icon) {background:#11ae811c;color:color-mix(in srgb,#12ad84 73%, var(--ink))}\n.jo :is(em.warn,.warn .jo-icon,.jo-note.warn,p.warn) {background:#f5a0231c;color:color-mix(in srgb,#e08a0a 72%, var(--ink))}\n.jo .jo-note,.jo .jo-body aside {border-radius:9px;padding:12px 16px;background:var(--tint);overflow-wrap:anywhere}\n.jo .jo-panel>.jo-note {margin:0 16px 12px}\n.jo nav {border-bottom:1px solid var(--line);padding:0 16px;overflow:auto}\n.jo nav button {border:0;border-bottom:3px solid transparent;border-radius:0;background:none;white-space:nowrap;padding:14px}\n.jo nav button.active {color:var(--brand);border-bottom-color:currentColor;font-weight:600}\n.jo .jo-query {flex:1;max-width:480px;min-width:min(285px,100%)}\n.jo .jo-query :is(input,select),.jo .jo-body input {\n  padding:7px 10px;border:1px solid var(--line);border-radius:8px;min-width:0;color:inherit;background:var(--paper);appearance:auto;\n}\n.jo .jo-query input {flex:1}\n.jo .jo-body input {display:block;width:100%;margin-top:8px}\n.jo input[type=checkbox]:not(.jo-form *) {width:17px;height:17px;flex-shrink:0;appearance:auto;accent-color:var(--brand);cursor:pointer}\n.jo .jo-empty {padding:45px 16px 60px;text-align:center;color:var(--muted)}\n.jo .jo-row,.jo .jo-result {padding:13px 20px;border-top:1px solid var(--line);overflow-wrap:anywhere}\n.jo .jo-row {display:grid;grid-template-columns:2fr 1fr 1.4fr minmax(155px,1fr);gap:14px;align-items:center}\n.jo .jo-row:hover {background:var(--wash)}\n.jo .jo-row>*,.jo .jo-name>div {min-width:0}\n.jo .jo-name :is(strong,small),.jo .jo-gallery :is(strong,small) {display:block;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}\n.jo .jo-name strong {font-weight:600}\n.jo .jo-head {background:var(--wash);color:var(--muted);padding-block:8px;font-size:12px}\n.jo .jo-head span:last-child {text-align:right}\n.jo .jo-gallery {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:15px;padding:6px 18px 18px}\n.jo .jo-gallery>div {position:relative;min-width:0}\n.jo .jo-gallery input {position:absolute;left:10px;top:10px}\n.jo .jo-gallery button {display:block;width:100%;text-align:left;border:0;padding:0 0 6px}\n.jo .jo-gallery :is(strong,small) {padding-inline:4px}\n.jo .jo-art {position:relative;aspect-ratio:2/3;display:grid;place-items:center;background:var(--wash);border-radius:9px;overflow:hidden;margin-bottom:7px}\n.jo .jo-art img {position:absolute;inset:0;width:100%;height:100%;object-fit:cover}\n.jo .jo-art em {position:absolute;bottom:6px;left:6px;background:#151a28cc;color:white}\n.jo .jo-shade {position:absolute;inset:0;z-index:5;display:grid;place-items:center;padding:16px;background:#1118277a}\n.jo .jo-modal {border-radius:14px;width:min(500px,100%);max-height:100%;overflow:auto;background:var(--paper);box-shadow:0 14px 44px #07142933;overflow-wrap:anywhere}\n.jo .jo-modal .jo-tools {border-bottom:1px solid var(--line);font-size:16px}\n.jo .jo-body {padding:20px}\n.jo .jo-body :is(aside,p,label) {display:block;margin:0 0 16px}\n.jo .jo-body aside {background:var(--wash)}\n.jo .jo-layout {display:grid;grid-template-columns:156px minmax(0,1fr);gap:16px;align-items:start}\n.jo .jo-menu {position:sticky;top:0;display:grid;gap:4px;padding:8px}\n.jo .jo-menu button {justify-content:start;gap:10px;padding:10px 14px;border-color:transparent}\n.jo .jo-fields {padding:0 16px 18px}\n.jo .jo-fields nav {padding:0}\n.jo .jo-fields .jo-tools {padding:14px 0 0}\n.jo .jo-fields .jo-note {margin-top:12px}\n.jo .jo-form {padding:20px 0 10px;overflow-wrap:anywhere}\n.jo .jo-form img {max-width:100%;display:block;margin:auto}\n.jo .jo-form .v-alert__content {white-space:pre-line}\n.jo .jo-form .v-input {min-width:0}\n.jo .jo-segment {gap:2px;background:var(--wash);padding:3px;border-radius:9px}\n.jo .jo-segment button {border:0;background:transparent}\n.jo .jo-segment button.active {background:var(--paper);box-shadow:0 1px 5px #13223822;color:var(--brand)}\n@container console (max-width:760px) {\n  .jo .jo-layout {grid-template-columns:100%;gap:10px}\n  .jo .jo-menu {position:static;grid-template-columns:repeat(3,1fr);padding:5px;gap:2px}\n  .jo .jo-menu button {justify-content:center;padding:6px 0;gap:4px}\n  .jo .jo-cards {grid-template-columns:repeat(2,1fr);gap:8px}\n  .jo .jo-cards button {padding:10px 12px}\n  .jo .jo-cards b {font-size:22px;margin:0}\n  .jo .jo-main {padding:10px}\n  .jo .jo-row {grid-template-columns:minmax(0,1fr) auto;gap:9px;font-size:13px}\n  .jo .jo-head {display:none}\n  .jo .jo-row>span:nth-child(2) {text-align:right}\n  .jo .jo-task {grid-template-columns:1fr auto;gap:7px;padding:10px 12px}\n  .jo .jo-task div:nth-child(2) {grid-area:2/1/3/3}\n  .jo nav {gap:0;padding:0 4px;justify-content:space-around}\n  .jo nav button {padding:12px 4px;font-size:13px}\n  .jo :is(header,footer,.jo-tools,.jo-row) {padding:10px 12px}\n  .jo .jo-query {max-width:none}\n  .jo .jo-actions {gap:4px}\n  .jo button:not(.jo-form *,.jo-menu *,nav *,.jo-cards *,.jo-gallery *) {font-size:13px;padding:5px 8px}\n  .jo .jo-gallery {grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;padding:10px}\n  .jo .jo-title {font-size:15px;gap:6px}\n  .jo .jo-title .jo-icon {display:none}\n}\n@container console (max-width:385px) {\n  .jo .jo-menu .jo-icon,.jo .jo-cards .jo-icon {display:none}\n  .jo .jo-cards small {font-size:11px}\n  .jo nav button {font-size:12px}\n  .jo .jo-fields {padding-inline:10px}\n}\n.jo .jo-form > .v-row {margin-inline:0}\n.jo .jo-form > .v-row > [class*=\"v-col\"] {padding-inline:8px}\n\n.jo header {display:grid;grid-template-columns:auto 1fr 44px;gap:18px;flex:none;padding:12px 14px 12px 20px}\n.jo header .jo-actions {justify-content:flex-start}\n.jo button.jo-close {width:44px;height:44px;min-width:44px;border:0;border-radius:50%;padding:0;color:var(--ink);background:transparent}\n.jo button.jo-close .jo-icon {width:24px;height:24px}\n.jo button.jo-close:focus-visible {outline:2px solid var(--brand)}\n.jo button.jo-danger {color:color-mix(in srgb,#ed424b 75%,var(--ink));background:#ed424b12;border-color:#ed424b55}\n.jo button.jo-danger:not(:disabled):hover {color:white;background:#bd2839;border-color:#bd2839}\n.jo .jo-shade {grid-template-columns:minmax(0,1fr);grid-template-rows:minmax(0,1fr)}\n@container console (max-width:920px) {\n  .jo .jo-gallery {grid-template-columns:repeat(4,minmax(0,1fr))}\n}\n@container console (max-width:610px) {\n  .jo .jo-gallery {grid-template-columns:repeat(3,minmax(0,1fr))}\n  .jo header {padding:8px 8px 10px 14px;gap:6px}\n}\n@container console (max-width:460px) {\n  .jo header {grid-template-columns:1fr 44px}\n  .jo header .jo-close {grid-area:1/2}\n  .jo header .jo-actions {grid-area:2/1/3/3;gap:8px}\n  .jo .jo-task {grid-template-columns:1fr}\n  .jo .jo-task div:nth-child(2) {grid-area:auto}\n  .jo .jo-task .jo-actions {justify-content:flex-start;gap:8px}\n  .jo .jo-gallery {grid-template-columns:repeat(2,minmax(0,1fr))}\n}\n")
  // Inline strokes also work when MoviePilot has no MDI webfont installed.
  const paths = {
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
      let seq=0
      function clear(){seq++;if(src.value)URL.revokeObjectURL(src.value);src.value=''}
      watch(()=>p.url,async url=>{
        clear()
        const ticket=seq
        try {
          const blob=await p.api.get(url,{responseType:'blob',feedback:'silent'})
          if(ticket===seq && blob?.size && blob.type.startsWith('image/')) src.value=URL.createObjectURL(blob)
        } catch {}
      },{immediate:true})
      onUnmounted(clear)
      return ()=>src.value ? h('img',{src:src.value,alt:p.alt,loading:'lazy'}) : h('span',{class:'jo-fallback'},p.alt)
    }
  }

  const Page = {
    props,emits,components:{Style,Picture,Glyph},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, toDisplayString: _toDisplayString, createElementVNode: _createElementVNode, createTextVNode: _createTextVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, createCommentVNode: _createCommentVNode, renderList: _renderList, Fragment: _Fragment, normalizeClass: _normalizeClass, vModelText: _vModelText, withDirectives: _withDirectives, vModelSelect: _vModelSelect, createBlock: _createBlock, vModelCheckbox: _vModelCheckbox, withKeys: _withKeys, withModifiers: _withModifiers } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")
  const _component_Picture = _resolveComponent("Picture")

  return (_openBlock(), _createElementBlock("div", {
    class: "jo",
    onKeydown: _withKeys(_withModifiers($event => (!_ctx.submitting && (_ctx.modal=null)), ["stop"]), ["esc"])
  }, [
    _createVNode(_component_Style),
    _createElementVNode("header", null, [
      _createElementVNode("div", { class: "jo-title" }, [
        _createVNode(_component_Glyph, { name: "film" }),
        _createElementVNode("div", null, [
          _createTextVNode("番号刮削助手"),
          _createElementVNode("small", null, "运行概览 · " + _toDisplayString(_ctx.data?.version||'2.1.1'), 1 /* TEXT */)
        ])
      ]),
      _createElementVNode("div", { class: "jo-actions" }, [
        _createElementVNode("button", {
          onClick: $event => (_ctx.refresh())
        }, [
          _createVNode(_component_Glyph, { name: "refresh" }),
          _createTextVNode("刷新")
        ], 8 /* PROPS */, ["onClick"]),
        (_ctx.show_switch!==false)
          ? (_openBlock(), _createElementBlock("button", {
              key: 0,
              onClick: $event => (_ctx.$emit('switch')),
              class: "jo-link"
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
    ]),
    _createElementVNode("div", { class: "jo-main" }, [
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
            _createElementVNode("div", { class: "jo-cards" }, [
              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.cards, (c) => {
                return (_openBlock(), _createElementBlock("button", {
                  key: c[0],
                  class: _normalizeClass(c[5]),
                  onClick: $event => (_ctx.go(c[3],c[4]))
                }, [
                  _createVNode(_component_Glyph, {
                    name: c[6]
                  }, null, 8 /* PROPS */, ["name"]),
                  _createElementVNode("span", null, _toDisplayString(c[0]), 1 /* TEXT */),
                  _createElementVNode("b", null, _toDisplayString(c[1]), 1 /* TEXT */),
                  _createElementVNode("small", null, _toDisplayString(c[2]), 1 /* TEXT */)
                ], 10 /* CLASS, PROPS */, ["onClick"]))
              }), 128 /* KEYED_FRAGMENT */))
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
            (_ctx.data.manual.running || _ctx.data.retranslate.running)
              ? (_openBlock(), _createElementBlock("div", {
                  key: 3,
                  class: "jo-note"
                }, [
                  (_ctx.data.manual.running)
                    ? (_openBlock(), _createElementBlock("span", { key: 0 }, "手动整理　" + _toDisplayString(_ctx.data.manual.done) + " / " + _toDisplayString(_ctx.data.manual.total) + "　" + _toDisplayString(_ctx.data.manual.current), 1 /* TEXT */))
                    : _createCommentVNode("v-if", true),
                  (_ctx.data.retranslate.running)
                    ? (_openBlock(), _createElementBlock("span", { key: 1 }, "批量重译　" + _toDisplayString(_ctx.data.retranslate.done) + " / " + _toDisplayString(_ctx.data.retranslate.total), 1 /* TEXT */))
                    : _createCommentVNode("v-if", true)
                ]))
              : _createCommentVNode("v-if", true),
            (_ctx.busy || _ctx.tasks.error || _ctx.tasks.message)
              ? (_openBlock(), _createElementBlock("p", {
                  key: 4,
                  role: "status",
                  class: "jo-note"
                }, _toDisplayString(_ctx.busy?'任务执行中，完成后自动更新':_ctx.tasks.error||_ctx.tasks.message), 1 /* TEXT */))
              : _createCommentVNode("v-if", true),
            _createElementVNode("section", { class: "jo-panel" }, [
              _createElementVNode("nav", null, [
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.tabs, (t) => {
                  return (_openBlock(), _createElementBlock("button", {
                    key: t[0],
                    class: _normalizeClass({active:_ctx.section===t[0]}),
                    onClick: $event => (_ctx.go(t[0]))
                  }, [
                    _createTextVNode(_toDisplayString(t[1]), 1 /* TEXT */),
                    (t[0]==='issues')
                      ? (_openBlock(), _createElementBlock("span", { key: 0 }, _toDisplayString(_ctx.data.issue_total), 1 /* TEXT */))
                      : _createCommentVNode("v-if", true)
                  ], 10 /* CLASS, PROPS */, ["onClick"]))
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
                          ? (_openBlock(), _createElementBlock("button", {
                              key: 1,
                              class: "jo-link",
                              disabled: !_ctx.checked.length||_ctx.busy||_ctx.loading,
                              onClick: $event => (_ctx.open('retry',_ctx.checked))
                            }, "重试所选 " + _toDisplayString(_ctx.checked.length), 9 /* TEXT, PROPS */, ["disabled", "onClick"]))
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
                          : (_openBlock(), _createElementBlock(_Fragment, { key: 4 }, [
                              _createElementVNode("div", { class: "jo-row jo-head" }, [
                                _createElementVNode("span", null, "文件 / 来源"),
                                _createElementVNode("span", null, "状态"),
                                _createElementVNode("span", null, _toDisplayString(_ctx.section==='issues'?'下一步':'附件 / 版本'), 1 /* TEXT */),
                                _createElementVNode("span", null, "操作")
                              ]),
                              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.rows, (r) => {
                                return (_openBlock(), _createElementBlock("div", {
                                  class: "jo-row",
                                  key: _ctx.section+r.id
                                }, [
                                  _createElementVNode("div", { class: "jo-name" }, [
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
                                      : _createCommentVNode("v-if", true),
                                    _createElementVNode("div", null, [
                                      _createElementVNode("strong", null, _toDisplayString(r.src?_ctx.short(r.src):r.number), 1 /* TEXT */),
                                      _createElementVNode("small", null, _toDisplayString(r.src?'115 转存 · 尝试 '+r.attempts+' 次':r.title||r.entry_type), 1 /* TEXT */)
                                    ])
                                  ]),
                                  (_ctx.section==='issues')
                                    ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
                                        _createElementVNode("span", null, [
                                          _createElementVNode("em", {
                                            class: _normalizeClass(r.retry_at===0?'ok':r.retry_at<0?'warn':'')
                                          }, _toDisplayString(r.retry_at===0?'已安排重试':r.label), 3 /* TEXT, CLASS */)
                                        ]),
                                        _createElementVNode("div", null, [
                                          _createTextVNode(_toDisplayString(_ctx.when(r.retry_at)), 1 /* TEXT */),
                                          (r.corrected)
                                            ? (_openBlock(), _createElementBlock("small", { key: 0 }, _toDisplayString(r.corrected), 1 /* TEXT */))
                                            : _createCommentVNode("v-if", true)
                                        ]),
                                        _createElementVNode("div", { class: "jo-actions" }, [
                                          _createElementVNode("button", {
                                            onClick: $event => (_ctx.open('detail',[r]))
                                          }, _toDisplayString(r.retry_at<0&&r.reason!=='number'?'核对文件':'详情'), 9 /* TEXT, PROPS */, ["onClick"]),
                                          (_ctx.canRetry(r))
                                            ? (_openBlock(), _createElementBlock("button", {
                                                key: 0,
                                                class: "jo-link",
                                                disabled: _ctx.busy,
                                                onClick: $event => (_ctx.open('retry',[r]))
                                              }, "重试", 8 /* PROPS */, ["disabled", "onClick"]))
                                            : (r.reason==='number'&&r.retry_at!==0)
                                              ? (_openBlock(), _createElementBlock("button", {
                                                  key: 1,
                                                  class: "jo-link",
                                                  onClick: $event => (_ctx.open('correct',[r]))
                                                }, "改番号", 8 /* PROPS */, ["onClick"]))
                                              : _createCommentVNode("v-if", true)
                                        ])
                                      ], 64 /* STABLE_FRAGMENT */))
                                    : (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                                        _createElementVNode("span", null, [
                                          _createElementVNode("em", {
                                            class: _normalizeClass(r.status==='成功'?'ok':'warn')
                                          }, _toDisplayString(r.status), 3 /* TEXT, CLASS */),
                                          _createElementVNode("small", null, _toDisplayString(r.created_at), 1 /* TEXT */)
                                        ]),
                                        _createElementVNode("div", null, [
                                          _createTextVNode(_toDisplayString(r.check?.video===false?'视频缺失':r.checked_at?(_ctx.missing(r.check)?'缺 '+_ctx.missing(r.check):'附件齐全'):'未检查'), 1 /* TEXT */),
                                          _createElementVNode("small", null, _toDisplayString([r.quality,r.badges,r.subtitle_source].filter(Boolean).join(' · ')), 1 /* TEXT */)
                                        ]),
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
                                ]))
                              }), 128 /* KEYED_FRAGMENT */))
                            ], 64 /* STABLE_FRAGMENT */)),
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
              (_ctx.section==='services')
                ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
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
                        class: "jo-row",
                        key: s.name
                      }, [
                        _createElementVNode("strong", null, _toDisplayString(s.name), 1 /* TEXT */),
                        _createElementVNode("span", null, [
                          _createElementVNode("em", {
                            class: _normalizeClass(s.state==='冷却中'?'warn':s.state==='可用'?'ok':'')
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
                ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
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
    ]),
    (_ctx.modal)
      ? (_openBlock(), _createElementBlock("div", {
          key: 0,
          class: "jo-shade",
          onClick: _withModifiers($event => (!_ctx.submitting && (_ctx.modal=null)), ["self"])
        }, [
          _createElementVNode("div", {
            class: "jo-modal",
            role: "dialog",
            "aria-modal": "true"
          }, [
            _createElementVNode("div", { class: "jo-tools" }, [
              _createElementVNode("strong", null, _toDisplayString(_ctx.actions[_ctx.modal.action]||(_ctx.modal.action==='offline'?'115 离线断点':'记录详情')), 1 /* TEXT */),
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
                          _createElementVNode("b", null, _toDisplayString(r.number||_ctx.short(r.src)), 1 /* TEXT */),
                          _createTextVNode(" · " + _toDisplayString(r.label||r.status), 1 /* TEXT */),
                          _createElementVNode("p", null, _toDisplayString(r.title||r.message), 1 /* TEXT */),
                          (r.title&&r.message)
                            ? (_openBlock(), _createElementBlock("p", { key: 0 }, _toDisplayString(r.message), 1 /* TEXT */))
                            : _createCommentVNode("v-if", true),
                          (r.reason)
                            ? (_openBlock(), _createElementBlock("p", { key: 1 }, [
                                _createTextVNode(_toDisplayString(_ctx.hints[r.reason]), 1 /* TEXT */),
                                (r.corrected)
                                  ? (_openBlock(), _createElementBlock("small", { key: 0 }, "指定番号　" + _toDisplayString(r.corrected), 1 /* TEXT */))
                                  : _createCommentVNode("v-if", true)
                              ]))
                            : _createCommentVNode("v-if", true),
                          _createElementVNode("aside", null, [
                            _createTextVNode("来源　" + _toDisplayString(r.src||r.src_path||'未知'), 1 /* TEXT */),
                            _createElementVNode("br"),
                            _createTextVNode("目标　" + _toDisplayString(r.target||r.dest_path||'暂无'), 1 /* TEXT */),
                            _createElementVNode("br"),
                            _createTextVNode("记录编号　" + _toDisplayString(r.id), 1 /* TEXT */)
                          ]),
                          (r.src&&r.retry_at!==0)
                            ? (_openBlock(), _createElementBlock("div", {
                                key: 2,
                                class: "jo-actions"
                              }, [
                                (_ctx.canRetry(r)||r.reason==='number')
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
                                    }, "重试", 8 /* PROPS */, ["onClick"]))
                                  : _createCommentVNode("v-if", true),
                                (['subtitle','verify','conflict'].includes(r.reason))
                                  ? (_openBlock(), _createElementBlock("button", {
                                      key: 2,
                                      onClick: $event => (_ctx.open('review',[r]))
                                    }, "已人工复核", 8 /* PROPS */, ["onClick"]))
                                  : _createCommentVNode("v-if", true)
                              ]))
                            : _createCommentVNode("v-if", true),
                          (r.status==='成功')
                            ? (_openBlock(), _createElementBlock(_Fragment, { key: 3 }, [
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
                    : (_openBlock(), _createElementBlock(_Fragment, { key: 3 }, [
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
      emit('layout',{maxWidth:'76rem'})
      const api=p.api, data=ref(null), page=ref(1), total=ref(0), rows=ref([])
      const section=ref('issues'), state=ref(''), query=ref(''), posters=ref(false)
      const chosen=ref([]), modal=ref(null), number=ref(''), loading=ref(false), error=ref(''), submitting=ref(false)
      const notice=ref('')
      const tabs=[['issues','待处理'],['history','入库记录'],['services','服务状态'],['report','维护结果']]
      const filters=computed(()=>section.value==='issues'?
        [['','全部状态'],['number','需改番号'],['no_meta','未找到资料'],['network','来源异常'],['review','需复核'],['scheduled','已安排']]:
        [['','全部记录'],['today','今日成功'],['成功','整理成功'],['missing','附件缺失'],['complete','附件齐全'],['失败','失败'],['跳过','跳过']])
      const actions={cancelOffline:'取消 115 批量离线任务',retry:'安排重试',correct:'修正并重试',review:'标记已复核',repair:'补缺失附件',subtitle:'只补字幕',audit:'检查附件',translate:'重新翻译',poster:'更换封面',rescrape:'重新刮削'}
      const hints={
        number:'未识别出有效番号，请核对文件名并填写正确番号。',
        network:'连接或刮削源异常，系统将按退避时间重试。',
        no_meta:'尚未匹配到资料。可以核对番号，或等待下轮重试。',
        verify:'转存结果尚未核实，请核对两端文件和大小后再确认。',
        conflict:'目标已有文件，请核对版本和文件大小，避免覆盖。',
        subtitle:'请核对字幕是否已正确匹配和转存。'
      }
      const details={
        retry:'只重试所选任务，下一轮 115 监控时处理。',correct:'修改本条识别结果，不更改源文件名。下一轮 115 监控时处理。',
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
          {name:'AI 翻译',state:d.ai_until>now?'冷却中':d.provider==='off'?'未启用':'已配置',text:d.provider+' · 词典'+(d.dict_ready?'就绪':'未就绪'),until:d.ai_until,probe:'ai'},
          {name:'115 转存',state:d.monitor?'已启用':'未启用',text:'待补传 '+d.pending+' 个目录',probe:'115'},
          {name:'qB 清理',state:d.cleanup?'已启用':'未启用',text:'待复核 '+d.review+' 条',probe:'qb'},...list]
      })
      const filteredServices=computed(()=>services.value.filter(s=>
        s.name.toLowerCase().includes(query.value.trim().toLowerCase()) &&
        (!state.value||(state.value==='cooling'?s.state==='冷却中':s.state!=='未启用'))))
      const cards=computed(()=>{
        const d=data.value
        return d?[
          ['今日入库',d.stats.today_ok,'累计成功 '+d.stats.total_ok+' 条','history','today','ok','film'],
          ['待处理',d.issue_total,'115 失败与人工复核','issues','','warn','pending'],
          ['附件缺失',d.checked?d.missing:'—',d.checked?'已检查 '+d.checked+' 条':'尚未检查','history','missing','blue','folder'],
          ['服务冷却',services.value.filter(s=>s.state==='冷却中').length,'查看来源与连接状态','services','','blue','pulse']
        ]:[]
      })
      const tasks=computed(()=>data.value?.report||{})
      const bo=computed(()=>data.value?.offline||{})
      const canRetry=r=>['network','no_meta'].includes(r.reason)&&r.retry_at!==0
      const eligible=computed(()=>rows.value.filter(r=>section.value==='issues'?canRetry(r):r.status==='成功'))
      const checked=computed(()=>eligible.value.filter(r=>chosen.value.includes(r.id)))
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
      function search(ms=0){clearTimeout(debounce);page.value=1;debounce=setTimeout(loadRows,ms)}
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
          data.value=info;error.value=''
          if(full||finished)await loadRows()
          if(!closed&&token===request&&(info.busy||info.manual?.running||info.offline.cancelling||info.offline.running||info.retranslate?.running))
            timer=setTimeout(()=>refresh(false),(info.busy||info.offline.cancelling)?1500:8000)
        } catch {error.value='读取插件状态失败，请刷新重试'}
      }
      function open(action,items=[],before=0){
        number.value=items[0]?.corrected||''
        modal.value={action,items,before,row:items[0],offline:bo.value}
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
      async function submit(){
        if(busy.value||!data.value.enabled)return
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
      return {data,section,query,state,posters,chosen,loading,busy,modal,number,error,submitting,tabs,filters,actions,details,
        cards,hints,filteredServices,bo,rows,checked,eligible,canRetry,reportLine,missing,tasks,when,short,page,total,
        refresh,go,search,next,open,submit,all,root,notice,cancelOffline,...testTools(api)}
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
    base:['enabled','target_115_root','dest_on_exists','preserve_suffix','mirror_local_media','use_mp_proxy'],
    ingest:['target_storage','qb_downloaders','watch_local_dirs','local_transfer_mode','local_watch_enabled','cloud115_watch_dirs','cloud115_enabled','cloud115_mode','cloud115_clean_empty'],
    scrape_ai:['ai_provider','ai_model','ai_api_key','ai_base_url','plot_translate_mode','dict_pack_enabled'],
    mteam:['mteam_enabled','mteam_keyword','mteam_interval','mteam_batch_limit','mteam_only_free','qb_auto_delete_enabled','qb_auto_delete_delay'],
    external:['emby_refresh_enabled','webhook_url','tg_bot_enabled','tg_bot_token','tg_bot_chat_ids'],
    tools:['manual_rescrape_dir','manual_rescrape_number','manual_rescrape_in_place','manual_rescrape_refresh_artwork','manual_rescrape_on_exists','manual_rescrape_run_once','maintenance_action','maintenance_ids','maintenance_number','maintenance_before','maintenance_run','quota_alert','quota_resume','daily_summary']
  }
  const flatten = nodes => (nodes||[]).flatMap(n=>[n,...flatten(n.content)])
  const Config={
    props,emits,components:{Style,Picture,Glyph},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, toDisplayString: _toDisplayString, createElementVNode: _createElementVNode, createTextVNode: _createTextVNode, normalizeClass: _normalizeClass, openBlock: _openBlock, createElementBlock: _createElementBlock, createCommentVNode: _createCommentVNode, renderList: _renderList, Fragment: _Fragment, resolveDynamicComponent: _resolveDynamicComponent, createBlock: _createBlock } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")

  return (_openBlock(), _createElementBlock("div", { class: "jo jo-config" }, [
    _createVNode(_component_Style),
    _createElementVNode("header", null, [
      _createElementVNode("div", { class: "jo-title" }, [
        _createVNode(_component_Glyph, { name: "tune" }),
        _createElementVNode("div", null, [
          _createTextVNode("番号刮削助手"),
          _createElementVNode("small", null, "插件设置 · " + _toDisplayString(_ctx.model.enabled?'已开启':'已关闭'), 1 /* TEXT */)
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
    _createElementVNode("div", { class: "jo-main" }, [
      (_ctx.loading)
        ? (_openBlock(), _createElementBlock("p", { key: 0 }, "正在加载设置…"))
        : _createCommentVNode("v-if", true),
      (_ctx.error)
        ? (_openBlock(), _createElementBlock("p", { key: 1 }, [
            _createTextVNode(_toDisplayString(_ctx.error) + " ", 1 /* TEXT */),
            _createElementVNode("button", { onClick: _ctx.init }, "重试", 8 /* PROPS */, ["onClick"])
          ]))
        : _createCommentVNode("v-if", true),
      (_ctx.ready)
        ? (_openBlock(), _createElementBlock("div", {
            key: 2,
            class: "jo-layout"
          }, [
            _createElementVNode("aside", { class: "jo-menu" }, [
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
            ]),
            (_openBlock(), _createElementBlock("div", {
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
                            disabled: _ctx.checking,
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
            ]))
          ]))
        : _createCommentVNode("v-if", true)
    ]),
    _createElementVNode("footer", null, [
      _createElementVNode("button", {
        onClick: $event => (_ctx.$emit('switch'))
      }, "查看数据", 8 /* PROPS */, ["onClick"]),
      _createElementVNode("small", null, "保存后生效"),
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
      emit('layout',{maxWidth:'69rem'})
      const model=reactive(JSON.parse(JSON.stringify(p.initialConfig||{})))
      const tabs=ref({}), group=ref(0), sub=ref('base'), advanced=ref(false), loading=ref(true)
      const error=ref(''), ready=ref(false), uploading=ref(false), confirming=ref(false)
      const checks=testTools(p.api)
      async function init(){
        loading.value=true;error.value=''
        try{
          const result=unwrap(await p.api.get('plugin/form/'+p.pluginId))
          if(!result?.conf || !result?.model || !Object.keys(model).length)throw Error()
          const windows=flatten(result.conf).filter(n=>n.component==='VWindowItem')
          for(const w of windows)tabs.value[w.props.value.replace(/_tab$/,'')]=w.content
          if(!Object.keys(names).every(k=>tabs.value[k]?.length))throw Error()
          ready.value=true
        }catch{error.value='设置加载不完整，已阻止保存。请刷新后重试。'}
        finally{loading.value=false}
      }
      onMounted(init)
      const sources=computed(()=>Object.keys(model).filter(k=>k.startsWith('src_') && p.initialConfig[k]).map(k=>k.slice(4)))
      function select(i,key){
        group.value=i;sub.value=key||groups[i][2][0];checks.results.value=[]
        document.querySelector('.jo-config .jo-main')?.scrollTo(0,0)
      }
      const fields=computed(()=>{
        const nodes=tabs.value[sub.value]||[]
        if(advanced.value||!basic[sub.value])return nodes
        const items=flatten(nodes)
        return [{component:'VRow',content:basic[sub.value].map(k=>items.find(n=>n.props?.model===k)).filter(Boolean)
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
          delete attr.model
          attr.modelValue=model[key]
          attr['onUpdate:modelValue']=v=>{model[key]=v}
        }
        if(type==='VFileInput'){
          attr['onUpdate:modelValue']=readFile
          attr.hint=model._bo_upload_tip||'上传不超过 20 MB 的 txt 或 zip'
        }
        if(type==='VCard'&&attr.onClick){
          const id=attr.onClick.match(/watermark_style = '([^']+)'/)?.[1]
          attr.onClick=()=>{if(id)model.watermark_style=id}
          attr.color=model.watermark_style===id?'primary':undefined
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
        return runs
      })
      function save(){
        if(!ready.value||uploading.value)return
        if(actions.value.length&&!confirming.value){confirming.value=true;return}
        confirming.value=false
        emit('save',JSON.parse(JSON.stringify(model)))
      }
      return {model,groups,sub,names,group,select,advanced,basic,Fields,loading,error,ready,init,uploading,
        confirming,save,actions,sources,...checks}
    }
  }

  return {Page,Config}
}
