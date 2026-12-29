// Built by tools/customsitelogin-ui/build.cjs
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
  const Style = () => h('style', null, ".mp-dashboard {\n  --ink:rgb(var(--v-theme-on-surface,30,43,63));--paper:rgb(var(--v-theme-surface,255,255,255));\n  --line:rgba(var(--v-theme-on-surface,30,43,63),.13);--muted:rgba(var(--v-theme-on-surface,30,43,63),.66);\n  --wash:rgba(var(--v-theme-on-surface,30,43,63),.04);--tint:rgba(39,163,143,.10);\n  --brand:#097b70;--jade:color-mix(in srgb,#14ad95 65%,var(--ink));\n  --warn:color-mix(in srgb,#e08a0a 63%,var(--ink));--red:color-mix(in srgb,#eb535e 75%,var(--ink));\n  background:var(--paper);color:var(--ink);font-size:14px;line-height:1.55;text-align:start;\n  display:flex;flex-direction:column;width:100%;max-height:88vh;max-height:88dvh;overflow:hidden;\n  container:mpdash / inline-size;border-radius:16px;overflow-wrap:anywhere\n}\n.mp-dashboard * {box-sizing:border-box}\n.mp-dashboard :is(.bar,.heading,.find,nav,footer,.signals,.overview,.flex) {display:flex;align-items:center;gap:8px;min-width:0}\n.mp-dashboard :is(nav,footer,.signals,.flex) {flex-wrap:wrap}\n.mp-dashboard header {display:flex;align-items:center;padding:15px 15px 15px 24px;gap:8px;border-bottom:1px solid var(--line);flex:none;font-size:17px}\n.mp-dashboard .heading {font-size:19px;font-weight:700;letter-spacing:.35px;gap:12px}\n.mp-dashboard .heading svg {width:42px;height:42px;flex:none}\n.mp-dashboard small {display:block;font-size:12px;font-weight:400;color:var(--muted)}\n.mp-dashboard .heading small {font-size:11px;letter-spacing:.4px;font-weight:500}\n.mp-dashboard .icon {width:17px;height:17px;flex:none}\n.mp-dashboard :is(.push,.bar,header>b+button,.heading+button) {margin-inline-start:auto}\n.mp-dashboard :is(main,dialog>section) {padding:14px 24px 18px;overflow:auto;overscroll-behavior:contain;min-height:0}\n.mp-dashboard footer {flex:none;padding:12px 24px;border-top:1px solid var(--line);font-size:13px}\n.mp-dashboard :where(button,select,.find):not(:where(.form *)) {\n  display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:36px;padding:8px 12px;\n  font:inherit;font-size:13px;line-height:1.4;font-weight:600;border:1px solid var(--line);border-radius:9px;\n  color:inherit;background:var(--paper);cursor:pointer;max-width:100%;transition:background-color .16s,border-color .16s\n}\n.mp-dashboard :where(button):not(:where(.form *)):disabled {cursor:default;opacity:.5}\n.mp-dashboard :where(button):not(:where(.form *)):not(:disabled):hover {border-color:var(--brand);background:var(--tint)}\n.mp-dashboard :focus-visible {outline:2px solid #38b5a9;outline-offset:2px}\n.mp-dashboard button.primary {background:var(--brand);color:white;border-color:transparent}\n.mp-dashboard button.primary:hover:not(:disabled) {background:#08655d}\n.mp-dashboard button.close {width:42px;height:42px;border:0;padding:0;border-radius:50%;background:transparent;flex:none}\n.mp-dashboard .close .icon {width:23px;height:23px}\n.mp-dashboard button.link,.mp-dashboard nav button.active {background:var(--tint);color:var(--jade);border-color:transparent}\n.mp-dashboard .signals {gap:5px 19px;margin-bottom:14px;font-size:13px}\n.mp-dashboard .signals span:before {content:\"\";display:inline-block;width:8px;height:8px;margin-right:7px;border-radius:50%;background:#e39b46}\n.mp-dashboard .signals .on:before {background:#22b092}\n.mp-dashboard .signals small {margin-left:auto;font-variant-numeric:tabular-nums}\n.mp-dashboard .overview {padding:12px 18px 12px 12px;min-height:144px;border-radius:17px;color:#fff;background:linear-gradient(108deg,#122739,#124852)}\n.mp-dashboard .art {width:20%;max-width:197px;flex:none}\n.mp-dashboard .metrics {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));flex:1;min-width:0}\n.mp-dashboard .metrics button {position:relative;display:grid;justify-content:stretch;gap:3px;border:0;background:transparent;text-align:left;padding:12px 1.95cqw;color:white;font-weight:500}\n.mp-dashboard .metrics button+button:before {content:\"\";position:absolute;left:0;top:18%;height:64%;border-left:1px solid #bde9e82b}\n.mp-dashboard .metrics button:hover:not(:disabled),.mp-dashboard .metrics button.active {background:#a9fff112}\n.mp-dashboard .metrics button.active {box-shadow:inset 0 -2px #63dec8}\n.mp-dashboard .metrics span {display:flex;align-items:center;gap:7px;color:#e0f0f3;font-size:14px}\n.mp-dashboard .metrics .icon {color:#83dccc}\n.mp-dashboard .metrics strong {font-size:30px;font-variant-numeric:tabular-nums;color:white;font-weight:650}\n.mp-dashboard .metrics strong.green {color:#74e7c6}\n.mp-dashboard .metrics strong.warn {color:#ffcf91}\n.mp-dashboard .metrics small {font-size:12px;color:#b3d1d9}\n.mp-dashboard nav {gap:5px;border-bottom:1px solid var(--line);padding:13px 0}\n.mp-dashboard nav button {border-color:transparent;background:transparent;white-space:nowrap}\n.mp-dashboard nav button.active {box-shadow:inset 0 -2px #158d80}\n.mp-dashboard nav em {padding:1px 6px;border-radius:6px;font-size:12px;background:var(--wash);font-style:normal}\n.mp-dashboard .find,.mp-dashboard select:not(:where(.form *)) {font-weight:400;appearance:auto;min-width:0}\n.mp-dashboard .find {flex:1;max-width:360px;color:var(--muted);cursor:text}\n.mp-dashboard .find input {flex:1;min-width:0;font:inherit;border:none;outline:none;background:none;color:var(--ink)}\n.mp-dashboard .find:focus-within {border-color:var(--brand)}\n.mp-dashboard input[type=checkbox]:not(.form *) {width:17px;height:17px;flex:none;appearance:auto;accent-color:var(--brand);vertical-align:middle}\n.mp-dashboard .notice,.mp-dashboard .summary,.mp-dashboard article {background:var(--wash);padding:12px 14px;border-radius:10px;margin:12px 0;font-size:13px}\n.mp-dashboard .notice {color:var(--warn);background:#ea9b3422}\n.mp-dashboard .empty {padding:36px 0;text-align:center;color:var(--muted)}\n.mp-dashboard dialog {margin:auto;width:min(600px,94vw);max-height:85dvh;overflow:auto;color:var(--ink);background:var(--paper);border:1px solid var(--line);padding:0;border-radius:16px;overflow-wrap:anywhere}\n.mp-dashboard dialog[open] {display:flex;flex-direction:column}\n.mp-dashboard dialog::backdrop {background:#0b1e3180}\n.mp-dashboard dialog p {margin-block:10px}\n.mp-dashboard dialog footer {justify-content:flex-end}\n.mp-dashboard .hits button {width:100%;justify-content:space-between;text-align:left;padding:12px;flex-wrap:wrap;border:none;border-bottom:1px solid var(--line)}\n.mp-dashboard .menu {display:grid;grid-template-columns:repeat(var(--groups),minmax(0,1fr));padding:12px 0}\n.mp-dashboard .menu button {padding-inline:2px}\n.mp-dashboard .form {--v-theme-primary:21,141,128;padding-top:16px}\n.mp-dashboard .form>.v-card {border:none;overflow:visible;background:transparent}\n.mp-dashboard .form>.v-card>.v-card-text {padding:6px 4px 0!important}\n.mp-dashboard .form :is(.v-expansion-panel,.v-expansion-panel-title,.v-col,.v-input,.v-chip) {min-width:0;max-width:100%}\n.mp-dashboard .form .v-card-text>.v-row {margin-inline:0}\n.mp-dashboard .form .v-card-text>.v-row>[class*=\"v-col\"] {padding-inline:5px}\n.mp-dashboard .form .v-chip {height:auto;min-height:28px}\n.mp-dashboard .form .v-chip__content {white-space:normal;overflow-wrap:anywhere}\n.mp-dashboard .form [data-field].found {outline:2px solid #24b99f;outline-offset:3px;border-radius:8px}\n@container mpdash (max-width:920px) {\n .mp-dashboard .art {display:none}\n .mp-dashboard .metrics button {padding-inline:3cqw}\n}\n@container mpdash (max-width:760px) {\n .mp-dashboard :is(main,dialog>section,footer) {padding:12px 14px}\n .mp-dashboard header {padding:12px 7px 12px 14px;gap:5px}\n .mp-dashboard .heading {font-size:16px;gap:8px}\n .mp-dashboard .heading svg {width:34px;height:34px}\n .mp-dashboard button.close {width:36px;height:36px}\n .mp-dashboard .bar {gap:5px}\n .mp-dashboard .menu {grid-template-columns:repeat(3,minmax(0,1fr));gap:3px}\n .mp-dashboard .find {max-width:none}\n .mp-dashboard .metrics button {padding-inline:2cqw}\n .mp-dashboard .metrics small {font-size:11px}\n .mp-dashboard .form .v-expansion-panel-text__wrapper {padding-inline:10px}\n .mp-dashboard .form>.v-card>.v-card-text {padding-inline:0!important}\n}\n@container mpdash (max-width:610px) {\n .mp-dashboard .full,.mp-dashboard .metrics small,.mp-dashboard .metrics .icon {display:none}\n .mp-dashboard .signals {font-size:12px;gap:5px 10px;margin-bottom:10px}\n .mp-dashboard .signals small {font-size:11px}\n .mp-dashboard .overview {padding:8px 0;min-height:94px;border-radius:13px}\n .mp-dashboard .metrics span {font-size:12px;justify-content:center}\n .mp-dashboard .metrics button {padding:8px 0;text-align:center;gap:6px}\n .mp-dashboard .metrics strong {font-size:clamp(17px,5.6cqw,23px)}\n .mp-dashboard button:not(:where(.form *,.metrics *,.close)) {padding:7px 9px;font-size:12px}\n .mp-dashboard nav {gap:2px;justify-content:space-between;padding:11px 0}\n .mp-dashboard nav button:not(.form *) {font-size:12px;gap:3px;padding:8px 4px}\n .mp-dashboard nav em {font-size:11px;padding:1px 4px}\n .mp-dashboard small {font-size:11px}\n .mp-dashboard .menu button {white-space:normal}\n}\n@container mpdash (max-width:410px) {\n .mp-dashboard .heading {font-size:15px;gap:6px;letter-spacing:0}\n .mp-dashboard .heading small {font-size:10px;letter-spacing:0}\n .mp-dashboard .heading svg {width:30px;height:30px}\n .mp-dashboard nav em {display:none}\n .mp-dashboard nav button:not(.form *) {padding-inline:3px}\n .mp-dashboard .bar .primary .icon {display:none}\n}\n@container mpdash (max-width:340px) {\n .mp-dashboard .heading {font-size:14px}\n .mp-dashboard .heading svg {width:25px;height:25px}\n .mp-dashboard .metrics span {font-size:11px}\n .mp-dashboard .bar button:not(.form *) {padding-inline:6px}\n}\n.csl .csl-tools {padding:14px 0}\n.csl .ok {color:var(--jade)}\n.csl .auto {color:var(--warn)}\n.csl .issue {color:var(--red)}\n.csl .csl-row {display:grid;grid-template-columns:1.05fr 1fr 1.15fr minmax(296px,1.2fr);gap:16px;align-items:center;padding:16px 4px;border-top:1px solid var(--line);font-size:13px}\n.csl .csl-row:hover {background:var(--wash)}\n.csl .csl-row>div:first-child {flex-wrap:nowrap;font-size:14px;gap:12px}\n.csl .csl-row>div:last-child {gap:6px;justify-content:end}\n.csl .csl-row button {padding:7px 9px}\n.csl .csl-label {color:var(--muted);padding-block:9px;font-size:12px}\n.csl .csl-label span:last-child {text-align:end;padding-right:9px}\n.csl .csl-avatar {height:42px;width:42px;flex:none;display:grid;place-items:center;border-radius:12px;color:var(--jade);background:var(--tint);font-size:16px;font-weight:650}\n.csl .csl-avatar.xianbao {background:#208cf51c;color:color-mix(in srgb,#208cf5 72%,var(--ink))}\n.csl .csl-avatar.dian115 {background:#8964ea20;color:color-mix(in srgb,#9e77eb 75%,var(--ink))}\n.csl .csl-avatar.sehuatang {background:#f38d4320;color:var(--warn)}\n.csl .csl-badge {display:inline-block;border-radius:7px;padding:3px 8px;background:color-mix(in srgb,currentColor 10%,transparent);font-weight:550}\n.csl .csl-row small {margin-top:4px}\n.csl .csl-cloud .flex {margin-top:10px}\n.csl .csl-days {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:5px;margin:10px 0}\n.csl .csl-days button:not(.form *) {padding:7px 0;font-size:12px}\n.csl .csl-days .ok,.csl dialog button.active {background:var(--tint);color:var(--jade)}\n.csl .csl-days .issue {background:#e5536220;color:var(--red)}\n.csl .csl-days .active {outline:2px solid #28b196}\n.csl dialog nav {margin-bottom:10px}\n.csl .csl-plan {display:flex;width:100%;margin-top:6px;justify-content:space-between}\n.csl .form .v-expansion-panel-title {padding-inline:12px;flex-wrap:wrap}\n@container mpdash (max-width:960px) {\n .csl .csl-row {grid-template-columns:1fr 1fr;gap:10px}\n .csl .csl-row>div:nth-child(2) {text-align:end}\n .csl .csl-label {display:none}\n}\n@container mpdash (max-width:680px) {\n .csl .csl-row {grid-template-columns:1.3fr 1fr;gap:10px 4px;padding:13px 0}\n .csl .csl-row>div:nth-child(n+3) {grid-column:1/-1;justify-content:start}\n .csl .csl-row>div:first-child {font-size:13px;gap:6px}\n .csl .csl-avatar {width:31px;height:32px;font-size:13px;border-radius:9px}\n .csl .csl-row button:not(.form *) {padding:7px 6px}\n .csl footer small {flex:1}\n}\n")
  // Inline strokes also work when MoviePilot has no MDI webfont installed.
  const paths = {
    find:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6',
    done:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM8 12l3 3 5-6',
    wait:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2',
    alert:'M12 3 2 20h20L12 3ZM12 9v4m0 3v.2',
    text:'M4 6h16M4 12h16M4 18h10',
    close:'M5 5l14 14M19 5L5 19',
    refresh:'M20 5v6h-6M20 11a8 8 0 1 0-2 7',
    tune:'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4v4M17 10v4M6 16v4',
    calendar:'M3 5h18v16H3zM7 3v4M17 3v4M3 10h18M8 15l3 3 5-5',
  }
  const Glyph = ({name})=>h('svg',{class:'icon',viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    'stroke-width':name==='close'?2.2:1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'},[h('path',{d:paths[name]})])
  const props = ['api','pluginId','initialConfig','show_switch']
  const emits = ['layout','close','save','switch']
  const unwrap = x => x && typeof x.success === 'boolean' && 'data' in x && x.success ? x.data : x
  const root = 'plugin/CustomSiteLogin/'
  const sections=['基础与计划','98 堂','Chiphell','颠影','线报酷','通知与每日查漏','凭据与存储']
  const siteIndex={sehuatang:1,chiphell:2,dian115:3,xianbao:4}
  let nextSection=0
  const Snapshot={
    props:['api'],render:(function(){const { openBlock: _openBlock, createElementBlock: _createElementBlock, createCommentVNode: _createCommentVNode, createElementVNode: _createElementVNode, createTextVNode: _createTextVNode, renderList: _renderList, Fragment: _Fragment, toDisplayString: _toDisplayString, normalizeClass: _normalizeClass } = Vue

return function render(_ctx, _cache) {
  return (_openBlock(), _createElementBlock("section", { class: "csl-cloud" }, [
    (_ctx.busy)
      ? (_openBlock(), _createElementBlock("p", { key: 0 }, "正在检查已保存的来源…"))
      : (_ctx.error)
        ? (_openBlock(), _createElementBlock("p", { key: 1 }, [
            _createTextVNode("读取失败 "),
            _createElementVNode("button", { onClick: _ctx.check }, "重试", 8 /* PROPS */, ["onClick"])
          ]))
        : (_ctx.info)
          ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
              (!_ctx.info.sources.length)
                ? (_openBlock(), _createElementBlock("p", { key: 0 }, "当前使用手动凭据。"))
                : _createCommentVNode("v-if", true),
              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.info.sources, (s) => {
                return (_openBlock(), _createElementBlock("article", {
                  key: s.label
                }, [
                  _createElementVNode("b", null, _toDisplayString(s.label), 1 /* TEXT */),
                  _createElementVNode("small", null, _toDisplayString(s.updated || '无上传时间'), 1 /* TEXT */),
                  (s.error)
                    ? (_openBlock(), _createElementBlock("p", {
                        key: 0,
                        class: "issue"
                      }, _toDisplayString(s.error), 1 /* TEXT */))
                    : _createCommentVNode("v-if", true),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(s.sites, (c, k) => {
                    return (_openBlock(), _createElementBlock("div", {
                      class: "flex",
                      key: k
                    }, [
                      _createTextVNode(_toDisplayString(_ctx.info.sites[k]) + _toDisplayString(_ctx.info.selected.includes(k)?'':'（停用）') + " ", 1 /* TEXT */),
                      _createElementVNode("span", {
                        class: _normalizeClass(c.available?(c.status==='即将过期'?'auto':'ok'):'issue')
                      }, _toDisplayString(c.status), 3 /* TEXT, CLASS */),
                      (c.expires)
                        ? (_openBlock(), _createElementBlock("small", { key: 0 }, _toDisplayString(c.expires) + " 到期", 1 /* TEXT */))
                        : _createCommentVNode("v-if", true)
                    ]))
                  }), 128 /* KEYED_FRAGMENT */))
                ]))
              }), 128 /* KEYED_FRAGMENT */)),
              _createElementVNode("small", null, "按上传时间优先检查新凭据。这里仅检查快照，登录和 UID 以账号核验为准。")
            ], 64 /* STABLE_FRAGMENT */))
          : _createCommentVNode("v-if", true)
  ]))
}})(),
    setup(p){
      const info=ref(), error=ref(false), busy=ref(false)
      async function check(){
        busy.value=true;error.value=false
        try{
          const result=unwrap(await p.api.get(root+'credentials',{timeout:20000}))
          if(!result?.sources)throw Error()
          info.value=result
        }catch{error.value=true}
        finally{busy.value=false}
      }
      onMounted(check)
      return {info,error,busy,check}
    }
  }
  const Page={
    props,emits,components:{Style,Glyph,Snapshot},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, createElementVNode: _createElementVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, createTextVNode: _createTextVNode, createCommentVNode: _createCommentVNode, toDisplayString: _toDisplayString, normalizeClass: _normalizeClass, renderList: _renderList, Fragment: _Fragment, vModelText: _vModelText, withDirectives: _withDirectives, vModelSelect: _vModelSelect, withModifiers: _withModifiers } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")
  const _component_Snapshot = _resolveComponent("Snapshot")

  return (_openBlock(), _createElementBlock("div", { class: "mp-dashboard csl" }, [
    _createVNode(_component_Style),
    _createElementVNode("header", null, [
      _createElementVNode("div", { class: "heading" }, [
        (_openBlock(), _createElementBlock("svg", {
          xmlns: "http://www.w3.org/2000/svg",
          viewBox: "0 0 128 128",
          width: "512",
          height: "512",
          fill: "none",
          "aria-hidden": "true",
          class: "csl-logo"
        }, [
          _createElementVNode("defs", null, [
            _createElementVNode("linearGradient", {
              id: "csl-shell",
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
              id: "csl-jade",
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
              id: "csl-ice",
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
            fill: "url(#csl-shell)"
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
          _createElementVNode("rect", {
            x: "21",
            y: "27",
            width: "86",
            height: "82",
            rx: "17",
            fill: "#081929",
            opacity: ".45"
          }),
          _createElementVNode("rect", {
            x: "21",
            y: "24",
            width: "86",
            height: "81",
            rx: "16",
            fill: "url(#csl-ice)"
          }),
          _createElementVNode("path", {
            d: "M21 49v-9q0-16 16-16h54q16 0 16 16v9Z",
            fill: "url(#csl-jade)"
          }),
          _createElementVNode("g", { "stroke-linecap": "round" }, [
            _createElementVNode("path", {
              d: "M43 21v13M85 21v13",
              stroke: "#164c56",
              "stroke-width": "13"
            }),
            _createElementVNode("path", {
              d: "M43 20v11M85 20v11",
              stroke: "#f4fffa",
              "stroke-width": "8"
            }),
            _createElementVNode("path", {
              d: "M44 75l13 13 27-27",
              stroke: "#0d7469",
              "stroke-width": "11",
              "stroke-linejoin": "round"
            })
          ])
        ])),
        _createElementVNode("div", null, [
          _createTextVNode("站点自动签到"),
          _createElementVNode("small", null, "MoviePilot　/　3.3.1")
        ])
      ]),
      _createElementVNode("div", { class: "bar" }, [
        _createElementVNode("button", {
          disabled: _ctx.busy,
          "aria-label": "刷新状态",
          title: "刷新状态",
          onClick: _ctx.refresh
        }, [
          _createVNode(_component_Glyph, { name: "refresh" }),
          _createElementVNode("span", { class: "full" }, "刷新")
        ], 8 /* PROPS */, ["disabled", "onClick"]),
        (_ctx.show_switch!==false)
          ? (_openBlock(), _createElementBlock("button", {
              key: 0,
              class: "primary",
              onClick: $event => (_ctx.settings())
            }, [
              _createVNode(_component_Glyph, { name: "tune" }),
              _createTextVNode("设置")
            ], 8 /* PROPS */, ["onClick"]))
          : _createCommentVNode("v-if", true)
      ]),
      _createElementVNode("button", {
        class: "close",
        "aria-label": "关闭",
        title: "关闭",
        onClick: $event => (_ctx.$emit('close'))
      }, [
        _createVNode(_component_Glyph, { name: "close" })
      ], 8 /* PROPS */, ["onClick"])
    ]),
    _createElementVNode("main", null, [
      (_ctx.error)
        ? (_openBlock(), _createElementBlock("p", {
            key: 0,
            role: "alert",
            class: "notice"
          }, _toDisplayString(_ctx.error), 1 /* TEXT */))
        : _createCommentVNode("v-if", true),
      (!_ctx.data&&!_ctx.error)
        ? (_openBlock(), _createElementBlock("p", { key: 1 }, "正在读取签到记录…"))
        : _createCommentVNode("v-if", true),
      (_ctx.data)
        ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
            _createElementVNode("div", { class: "signals" }, [
              _createElementVNode("span", {
                class: _normalizeClass({on:_ctx.data.enabled})
              }, "自动签到" + _toDisplayString(_ctx.data.enabled?'开启':'关闭'), 3 /* TEXT, CLASS */),
              _createElementVNode("span", {
                class: _normalizeClass({on:_ctx.data.enabled&&_ctx.data.evening})
              }, "晚间查漏" + _toDisplayString(_ctx.data.enabled&&_ctx.data.evening?'开启':'关闭'), 3 /* TEXT, CLASS */),
              _createElementVNode("small", null, "北京时间　" + _toDisplayString(_ctx.data.now), 1 /* TEXT */)
            ]),
            _createElementVNode("section", {
              class: "overview",
              "aria-label": "今日签到概览"
            }, [
              _createElementVNode("div", { class: "metrics" }, [
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.cards, ([id,label,n,hint,icon,tone]) => {
                  return (_openBlock(), _createElementBlock("button", {
                    key: id,
                    class: _normalizeClass({active:id&&_ctx.status===id}),
                    "aria-pressed": _ctx.status===id,
                    onClick: $event => (_ctx.status=_ctx.status===id?'':id)
                  }, [
                    _createElementVNode("span", null, [
                      _createVNode(_component_Glyph, { name: icon }, null, 8 /* PROPS */, ["name"]),
                      _createTextVNode(_toDisplayString(label), 1 /* TEXT */)
                    ]),
                    _createElementVNode("strong", {
                      class: _normalizeClass(tone)
                    }, _toDisplayString(n), 3 /* TEXT, CLASS */),
                    _createElementVNode("small", null, _toDisplayString(hint), 1 /* TEXT */)
                  ], 10 /* CLASS, PROPS */, ["aria-pressed", "onClick"]))
                }), 128 /* KEYED_FRAGMENT */))
              ]),
              (_openBlock(), _createElementBlock("svg", {
                class: "art",
                "aria-hidden": "true",
                viewBox: "0 0 224 140",
                fill: "none"
              }, [
                _createElementVNode("g", {
                  stroke: "#73dcca",
                  "stroke-width": "1.5"
                }, [
                  _createElementVNode("ellipse", {
                    cx: "114",
                    cy: "76",
                    rx: "100",
                    ry: "38",
                    transform: "rotate(-17 114 76)",
                    opacity: ".35",
                    "stroke-dasharray": "4 5"
                  }),
                  _createElementVNode("rect", {
                    x: "69",
                    y: "22",
                    width: "102",
                    height: "95",
                    rx: "12",
                    transform: "rotate(12 120 70)",
                    fill: "#215965"
                  })
                ]),
                _createElementVNode("g", { transform: "rotate(-9 108 73)" }, [
                  _createElementVNode("rect", {
                    x: "47",
                    y: "22",
                    width: "114",
                    height: "100",
                    rx: "14",
                    fill: "#092b3e",
                    stroke: "#8ff0d7",
                    "stroke-width": "2"
                  }),
                  _createElementVNode("path", {
                    d: "M47 47V36q0-14 14-14h86q14 0 14 14v11Z",
                    fill: "#63d7b9"
                  }),
                  _createElementVNode("path", {
                    d: "M73 14v16m62-16v16",
                    stroke: "#dcfff4",
                    "stroke-linecap": "round",
                    "stroke-width": "7"
                  }),
                  _createElementVNode("path", {
                    d: "M67 63h3m20 0h3m20 0h3m20 0h3M67 82h3m20 0h3m20 0h3M67 101h3m20 0h3",
                    stroke: "#8dd6d4",
                    "stroke-width": "10",
                    "stroke-linecap": "round"
                  })
                ]),
                _createElementVNode("circle", {
                  cx: "155",
                  cy: "94",
                  r: "32",
                  fill: "#173f4d",
                  stroke: "#75eac7",
                  "stroke-width": "3"
                }),
                _createElementVNode("path", {
                  d: "M140 94l10 10 20-21",
                  stroke: "#8dfad8",
                  "stroke-width": "7",
                  "stroke-linecap": "round",
                  "stroke-linejoin": "round"
                }),
                _createElementVNode("path", {
                  d: "M193 22q1 11 11 12-10 1-11 12-1-11-11-12 10-1 11-12",
                  fill: "#ffce8a"
                }),
                _createElementVNode("circle", {
                  cx: "28",
                  cy: "58",
                  r: "4",
                  fill: "#77dec6"
                })
              ]))
            ]),
            _createElementVNode("nav", null, [
              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList({'':'全部账号',..._ctx.data.sites}, (name, k) => {
                return (_openBlock(), _createElementBlock("button", {
                  key: k,
                  class: _normalizeClass({active:_ctx.site===k}),
                  onClick: $event => {_ctx.site=k;_ctx.status='';_ctx.query=''}
                }, [
                  _createTextVNode(_toDisplayString(name), 1 /* TEXT */),
                  _createElementVNode("em", null, _toDisplayString(_ctx.siteCount(k)), 1 /* TEXT */)
                ], 10 /* CLASS, PROPS */, ["onClick"]))
              }), 128 /* KEYED_FRAGMENT */))
            ]),
            _createElementVNode("div", { class: "flex csl-tools" }, [
              _createElementVNode("label", { class: "find" }, [
                _createVNode(_component_Glyph, { name: "find" }),
                _withDirectives(_createElementVNode("input", {
                  type: "search",
                  "aria-label": "搜索账号",
                  placeholder: "搜索站点、账号或 UID",
                  "onUpdate:modelValue": $event => ((_ctx.query) = $event)
                }, null, 8 /* PROPS */, ["onUpdate:modelValue"]), [
                  [_vModelText, _ctx.query]
                ])
              ]),
              _createElementVNode("small", { class: "push" }, "共 " + _toDisplayString(_ctx.rows.length) + " 个账号", 1 /* TEXT */)
            ]),
            (_ctx.rows.length)
              ? (_openBlock(), _createElementBlock("div", {
                  key: 0,
                  class: "csl-row csl-label"
                }, [
                  _createElementVNode("span", null, "站点与账号"),
                  _createElementVNode("span", null, "今日结果"),
                  _createElementVNode("span", null, "下一步"),
                  _createElementVNode("span", null, "账号操作")
                ]))
              : _createCommentVNode("v-if", true),
            (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.rows, (r) => {
              return (_openBlock(), _createElementBlock("div", {
                key: r.key,
                class: "csl-row"
              }, [
                _createElementVNode("div", { class: "flex" }, [
                  _createElementVNode("span", {
                    class: _normalizeClass(["csl-avatar", r.site])
                  }, _toDisplayString({sehuatang:'98',chiphell:'CH',dian115:'颠',xianbao:'酷'}[r.site]), 3 /* TEXT, CLASS */),
                  _createElementVNode("div", null, [
                    _createElementVNode("b", null, _toDisplayString(_ctx.data.sites[r.site]) + " · " + _toDisplayString(r.name), 1 /* TEXT */),
                    _createElementVNode("small", null, _toDisplayString(r.uid?'UID '+r.uid:'待绑定 UID'), 1 /* TEXT */)
                  ])
                ]),
                _createElementVNode("div", null, [
                  _createElementVNode("span", {
                    class: _normalizeClass(["csl-badge", r.group])
                  }, _toDisplayString(r.result), 3 /* TEXT, CLASS */),
                  _createElementVNode("small", null, _toDisplayString(r.at?.slice(11)||'暂无记录') + _toDisplayString(r.wheel?' · 转盘 '+(r.used??'—')+'/20':''), 1 /* TEXT */)
                ]),
                _createElementVNode("div", null, [
                  _createTextVNode(_toDisplayString(r.step), 1 /* TEXT */),
                  (r.message)
                    ? (_openBlock(), _createElementBlock("small", { key: 0 }, _toDisplayString(r.message), 1 /* TEXT */))
                    : (r.group!=='ok'&&r.attempts!=null)
                      ? (_openBlock(), _createElementBlock("small", { key: 1 }, "自动尝试 " + _toDisplayString(r.attempts) + " / " + _toDisplayString(r.limit), 1 /* TEXT */))
                      : (_openBlock(), _createElementBlock("small", { key: 2 }, _toDisplayString(r.source||(r.mode==='mp'?'CookieCloud':'手动 Cookie')), 1 /* TEXT */))
                ]),
                _createElementVNode("div", { class: "flex" }, [
                  _createElementVNode("button", {
                    class: "link",
                    onClick: $event => (_ctx.show('detail',r))
                  }, "详情", 8 /* PROPS */, ["onClick"]),
                  (_ctx.data.enabled)
                    ? (_openBlock(), _createElementBlock("button", {
                        key: 0,
                        disabled: _ctx.posting||r.running,
                        onClick: $event => (_ctx.act(r,'verify'))
                      }, _toDisplayString(r.running?'执行中':'只读核验'), 9 /* TEXT, PROPS */, ["disabled", "onClick"]))
                    : _createCommentVNode("v-if", true),
                  (r.can_run)
                    ? (_openBlock(), _createElementBlock("button", {
                        key: 1,
                        onClick: $event => (_ctx.show('confirm',r)),
                        class: "primary"
                      }, "补签", 8 /* PROPS */, ["onClick"]))
                    : _createCommentVNode("v-if", true),
                  (r.group==='issue'&&_ctx.show_switch!==false)
                    ? (_openBlock(), _createElementBlock("button", {
                        key: 2,
                        onClick: $event => (_ctx.settings(_ctx.siteIndex[r.site]))
                      }, "更新凭据", 8 /* PROPS */, ["onClick"]))
                    : _createCommentVNode("v-if", true)
                ])
              ]))
            }), 128 /* KEYED_FRAGMENT */)),
            (!_ctx.rows.length)
              ? (_openBlock(), _createElementBlock("p", {
                  key: 1,
                  class: "empty"
                }, _toDisplayString(_ctx.site&&!_ctx.data.selected.includes(_ctx.site)?'该站点未启用':_ctx.status||_ctx.query?'没有符合条件的账号':'暂无可用账号，请在设置中添加或启用'), 1 /* TEXT */))
              : _createCommentVNode("v-if", true)
          ], 64 /* STABLE_FRAGMENT */))
        : _createCommentVNode("v-if", true)
    ]),
    (_ctx.data)
      ? (_openBlock(), _createElementBlock("footer", { key: 0 }, [
          _createElementVNode("small", null, "22:30 · 查漏" + _toDisplayString(_ctx.data.enabled&&_ctx.data.evening?'开启':'关闭') + " · 汇总" + _toDisplayString(_ctx.data.enabled&&_ctx.data.summary?'开启':'关闭') + _toDisplayString(_ctx.data.reviewed?' · 今日已执行':''), 1 /* TEXT */),
          _createElementVNode("button", {
            class: "push link",
            onClick: $event => (_ctx.show('cloud'))
          }, "凭据检查", 8 /* PROPS */, ["onClick"])
        ]))
      : _createCommentVNode("v-if", true),
    _createElementVNode("dialog", {
      ref: "dialog",
      "aria-labelledby": "csl-heading",
      onCancel: _withModifiers(_ctx.hide, ["prevent"])
    }, [
      _createElementVNode("header", null, [
        _createElementVNode("b", { id: "csl-heading" }, _toDisplayString(_ctx.modal==='cloud'?'凭据检查':_ctx.selected?_ctx.data.sites[_ctx.selected.site]+' · '+_ctx.selected.name:''), 1 /* TEXT */),
        _createElementVNode("button", {
          class: "close",
          "aria-label": "关闭详情",
          onClick: _ctx.hide
        }, [
          _createVNode(_component_Glyph, { name: "close" })
        ], 8 /* PROPS */, ["onClick"])
      ]),
      (_ctx.modal==='cloud')
        ? (_openBlock(), _createElementBlock("section", { key: 0 }, [
            _createVNode(_component_Snapshot, { api: _ctx.api }, null, 8 /* PROPS */, ["api"]),
            (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.all, (r) => {
              return (_openBlock(), _createElementBlock("article", {
                key: r.key
              }, [
                _createElementVNode("b", null, _toDisplayString(_ctx.data.sites[r.site]) + " · " + _toDisplayString(r.name), 1 /* TEXT */),
                _createTextVNode(" · " + _toDisplayString(r.uid?'已绑定 UID':'待绑定 UID') + " ", 1 /* TEXT */),
                _createElementVNode("small", null, _toDisplayString(r.mode==='manual'?'手动凭据':'CookieCloud 自动选择') + " · " + _toDisplayString(r.source?'上次通过 '+r.source+' '+r.source_at:'暂无通过记录'), 1 /* TEXT */)
              ]))
            }), 128 /* KEYED_FRAGMENT */))
          ]))
        : (_ctx.selected&&_ctx.modal==='confirm')
          ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
              _createElementVNode("section", null, [
                _createTextVNode("确认给 " + _toDisplayString(_ctx.selected.name) + "（" + _toDisplayString(_ctx.selected.uid?'UID '+_ctx.selected.uid:'未绑定 UID') + "）补签？已完成的步骤将跳过。 ", 1 /* TEXT */),
                (_ctx.selected.wheel)
                  ? (_openBlock(), _createElementBlock("p", {
                      key: 0,
                      class: "auto"
                    }, "将按设置补足每日转盘 20 次，每次消耗 5 积分，最多消耗 100 积分。"))
                  : _createCommentVNode("v-if", true)
              ]),
              _createElementVNode("footer", null, [
                _createElementVNode("button", { onClick: _ctx.hide }, "取消", 8 /* PROPS */, ["onClick"]),
                _createElementVNode("button", {
                  class: "primary",
                  disabled: _ctx.posting||!_ctx.selected.can_run,
                  onClick: $event => (_ctx.act(_ctx.selected,'run'))
                }, "确认补签", 8 /* PROPS */, ["disabled", "onClick"])
              ])
            ], 64 /* STABLE_FRAGMENT */))
          : (_ctx.selected&&_ctx.modal==='detail')
            ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
                _createElementVNode("section", null, [
                  _createElementVNode("div", { class: "flex" }, [
                    _createElementVNode("b", {
                      class: _normalizeClass(_ctx.selected.group)
                    }, _toDisplayString(_ctx.selected.result), 3 /* TEXT, CLASS */),
                    _createTextVNode(_toDisplayString(_ctx.selected.step), 1 /* TEXT */)
                  ]),
                  _createElementVNode("small", null, "最近成功 " + _toDisplayString(_ctx.selected.stats.last||'—') + " · " + _toDisplayString(_ctx.selected.source||'暂无核验来源'), 1 /* TEXT */),
                  _createElementVNode("article", { class: "flex" }, [
                    _createElementVNode("div", null, "连续 " + _toDisplayString(_ctx.selected.stats.streak) + " 天", 1 /* TEXT */),
                    _createElementVNode("div", null, "本月成功 " + _toDisplayString(_ctx.selected.stats.observed?Math.round(_ctx.selected.stats.wins*100/_ctx.selected.stats.observed)+'%':'—') + "（" + _toDisplayString(_ctx.selected.stats.wins) + "/" + _toDisplayString(_ctx.selected.stats.observed) + " 天）", 1 /* TEXT */),
                    _createElementVNode("div", null, "本月收益 " + _toDisplayString(_ctx.selected.stats.earned??'—') + " " + _toDisplayString(_ctx.selected.unit), 1 /* TEXT */)
                  ]),
                  _createElementVNode("b", null, "近 30 天"),
                  _createElementVNode("small", null, "按有记录的日期统计，收益不含转盘。点日期查看当天日志。"),
                  _createElementVNode("div", { class: "csl-days" }, [
                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.selected.calendar, (d) => {
                      return (_openBlock(), _createElementBlock("button", {
                        key: d.day,
                        title: d.day,
                        class: _normalizeClass([d.state,{active:_ctx.date===d.day}]),
                        onClick: $event => (_ctx.choose(d.day))
                      }, _toDisplayString(d.day.slice(5).replace('-','/')), 11 /* TEXT, CLASS, PROPS */, ["title", "onClick"]))
                    }), 128 /* KEYED_FRAGMENT */))
                  ]),
                  _createElementVNode("small", null, [
                    _createElementVNode("span", { class: "ok" }, "● 成功"),
                    _createTextVNode("　"),
                    _createElementVNode("span", { class: "issue" }, "● 未确认"),
                    _createTextVNode("　灰色无记录")
                  ]),
                  _createElementVNode("nav", null, [
                    _createElementVNode("button", {
                      class: _normalizeClass({active:_ctx.view==='logs'}),
                      onClick: $event => (_ctx.view='logs')
                    }, "执行日志", 10 /* CLASS, PROPS */, ["onClick"]),
                    _createElementVNode("button", {
                      class: _normalizeClass({active:_ctx.view==='daily'}),
                      onClick: $event => (_ctx.view='daily')
                    }, "每日变化", 10 /* CLASS, PROPS */, ["onClick"])
                  ]),
                  _createElementVNode("div", { class: "flex" }, [
                    (_ctx.date)
                      ? (_openBlock(), _createElementBlock("button", {
                          key: 0,
                          onClick: $event => (_ctx.date='')
                        }, _toDisplayString(_ctx.date) + " ×", 9 /* TEXT, PROPS */, ["onClick"]))
                      : (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, _renderList([7,30,0], (n) => {
                          return _createElementVNode("button", {
                            key: n,
                            class: _normalizeClass({active:_ctx.range===n}),
                            onClick: $event => (_ctx.range=n)
                          }, _toDisplayString(n?'近 '+n+' 天':'全部'), 11 /* TEXT, CLASS, PROPS */, ["onClick"])
                        }), 64 /* STABLE_FRAGMENT */)),
                    _withDirectives(_createElementVNode("select", {
                      "aria-label": "结果筛选",
                      "onUpdate:modelValue": $event => ((_ctx.filter) = $event)
                    }, [
                      _createElementVNode("option", { value: "all" }, "全部结果"),
                      _createElementVNode("option", { value: "ok" }, "成功"),
                      _createElementVNode("option", { value: "failed" }, "未确认")
                    ], 8 /* PROPS */, ["onUpdate:modelValue"]), [
                      [_vModelSelect, _ctx.filter]
                    ])
                  ]),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.records.slice((_ctx.page-1)*10,_ctx.page*10), (log, i) => {
                    return (_openBlock(), _createElementBlock("article", { key: i }, [
                      (_ctx.view==='logs')
                        ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
                            _createTextVNode(_toDisplayString(log.at) + " · " + _toDisplayString(log.probe?'核验 · ':log.manual?'手动 · ':'') + _toDisplayString(log.result) + " ", 1 /* TEXT */),
                            _createElementVNode("small", null, _toDisplayString(log.source) + "　" + _toDisplayString(_ctx.selected.unit) + " " + _toDisplayString(log.balance??'—') + " " + _toDisplayString(log.reward!=null?' · 奖励 +'+log.reward:'') + " " + _toDisplayString(log.bonus!=null?' · 签到 +'+log.bonus:'') + " " + _toDisplayString(log.wheel!=null?' · 转盘 '+log.wheel+'/20':''), 1 /* TEXT */)
                          ], 64 /* STABLE_FRAGMENT */))
                        : (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                            _createTextVNode(_toDisplayString(log.day) + " · " + _toDisplayString(log.count) + " 次 · " + _toDisplayString(_ctx.selected.unit) + " " + _toDisplayString(log.balance??'—') + " ", 1 /* TEXT */),
                            _createElementVNode("small", null, _toDisplayString(log.delta==null?'无可比余额':'较 '+log.previous+' 变化 '+(log.delta>0?'+':'')+log.delta), 1 /* TEXT */)
                          ], 64 /* STABLE_FRAGMENT */))
                    ]))
                  }), 128 /* KEYED_FRAGMENT */)),
                  (!_ctx.records.length)
                    ? (_openBlock(), _createElementBlock("p", { key: 0 }, "暂无记录"))
                    : _createCommentVNode("v-if", true),
                  (_ctx.pages>1)
                    ? (_openBlock(), _createElementBlock("div", {
                        key: 1,
                        class: "flex"
                      }, [
                        _createElementVNode("button", {
                          disabled: _ctx.page===1,
                          onClick: $event => (_ctx.page--)
                        }, "上一页", 8 /* PROPS */, ["disabled", "onClick"]),
                        _createTextVNode(_toDisplayString(_ctx.page) + " / " + _toDisplayString(_ctx.pages), 1 /* TEXT */),
                        _createElementVNode("button", {
                          disabled: _ctx.page===_ctx.pages,
                          onClick: $event => (_ctx.page++)
                        }, "下一页", 8 /* PROPS */, ["disabled", "onClick"])
                      ]))
                    : _createCommentVNode("v-if", true)
                ]),
                (_ctx.data.enabled)
                  ? (_openBlock(), _createElementBlock("footer", { key: 0 }, [
                      (_ctx.selected.site==='chiphell')
                        ? (_openBlock(), _createElementBlock("button", {
                            key: 0,
                            disabled: _ctx.posting||_ctx.selected.running,
                            onClick: $event => (_ctx.act(_ctx.selected,'profile'))
                          }, "读取 UID", 8 /* PROPS */, ["disabled", "onClick"]))
                        : _createCommentVNode("v-if", true),
                      _createElementVNode("button", {
                        disabled: _ctx.posting||_ctx.selected.running,
                        onClick: $event => (_ctx.act(_ctx.selected,'verify'))
                      }, "只读核验", 8 /* PROPS */, ["disabled", "onClick"]),
                      (_ctx.selected.can_run)
                        ? (_openBlock(), _createElementBlock("button", {
                            key: 1,
                            class: "primary",
                            onClick: $event => (_ctx.show('confirm',_ctx.selected))
                          }, "手动补签", 8 /* PROPS */, ["onClick"]))
                        : _createCommentVNode("v-if", true)
                    ]))
                  : _createCommentVNode("v-if", true)
              ], 64 /* STABLE_FRAGMENT */))
            : _createCommentVNode("v-if", true)
    ], 40 /* PROPS, NEED_HYDRATION */, ["onCancel"])
  ]))
}})(),
    setup(p,{emit}){
      emit('layout',{maxWidth:'72rem'})
      const data=ref(), error=ref(''), busy=ref(false), posting=ref(false)
      const status=ref(''), site=ref(''), key=ref(''), modal=ref(''), dialog=ref()
      const date=ref(''), range=ref(30), view=ref('logs'), filter=ref('all'), page=ref(1)
      const all=computed(()=>data.value?.rows||[])
      const selected=computed(()=>all.value.find(x=>x.key===key.value))
      const siteRows=computed(()=>all.value.filter(x=>!site.value||x.site===site.value))
      const query=ref('')
      const rows=computed(()=>siteRows.value.filter(x=>
        (!status.value||x.group===status.value)&&
        [data.value.sites[x.site],x.name,x.uid].some(v=>String(v??'').toLowerCase().includes(query.value.trim().toLowerCase()))))
      const siteCount=k=>all.value.filter(x=>!k||x.site===k).length
      const cards=computed(()=>{
        const count=k=>siteRows.value.filter(x=>x.group===k).length
        const n=siteRows.value.length, done=count('ok')
        return [['','今日进度',n?Math.round(done*100/n)+'%':'—',done+' / '+n+' 个账号','calendar',''],
                ['ok','已完成',done,'今日任务成功','done','green'],
                ['auto','自动处理',count('auto'),'计划执行或复核','wait',''],
                ['issue','需处理',count('issue'),'需核验或更新凭据','alert','warn']]
      })
      const records=computed(()=>{
        if(!selected.value)return []
        const today=Date.parse(data.value.now.slice(0,10))
        return selected.value[view.value].filter(r=>(date.value?r.day===date.value:
          !range.value||today-Date.parse(r.day)<range.value*86400000)
          &&(filter.value==='all'||r.ok===(filter.value==='ok')))
      })
      watch([view,date,range,filter],()=>page.value=1)
      const pages=computed(()=>Math.max(1,Math.ceil(records.value.length/10)))
      watch(pages,n=>page.value=Math.min(page.value,n))
      let timer, stopped=false
      async function refresh(){
        if(busy.value)return
        clearTimeout(timer)
        busy.value=true;error.value=''
        try{
          const result=unwrap(await p.api.get(root+'dashboard'))
          if(!result?.rows)throw Error()
          data.value=result
          if(key.value&&!selected.value)hide()
        }catch{error.value='读取签到状态失败，请刷新重试'}
        finally{
          busy.value=false
          if(!stopped&&all.value.some(x=>x.running))timer=setTimeout(refresh,2200)
        }
      }
      onMounted(refresh)
      onUnmounted(()=>{stopped=true;clearTimeout(timer)})
      function settings(index=0){nextSection=index;emit('switch')}
      function show(type,r){
        key.value=r?.key||'';modal.value=type
        date.value='';range.value=30;filter.value='all';view.value='logs';page.value=1
        dialog.value.showModal()
        dialog.value.scrollTop=0
      }
      function hide(){dialog.value?.close();modal.value='';key.value=''}
      function choose(day){date.value=day;view.value='logs';filter.value='all'}
      async function act(r,action){
        if(posting.value||r.running)return
        posting.value=true
        try{
          const {site,aid,uid,wheel}=r
          const res=await p.api.post(root+'account_action',{site,aid,uid,action,wheel})
          hide()
          if(!res?.success){error.value=res?.message||'未能启动任务，请刷新';return}
          await refresh()
        }catch{hide();error.value='未收到任务确认，请刷新后核对状态'}
        finally{posting.value=false}
      }
      return {query,siteCount,data,error,busy,posting,status,site,rows,all,cards,selected,modal,dialog,records,date,
        range,view,filter,page,pages,refresh,settings,show,hide,choose,act,siteIndex}
    }
  }
    // Search the form schema only. Never index current values or credential hints.
  function useSettingsSearch(panels,group){
    const term=ref(''), container=ref(), opened=reactive(new Map())
    const fields=computed(()=>{
      const result=[]
      panels.value.forEach((panel,index)=>{
        function walk(node,branch){
          const {model:key,label}=node.props||{}
          if(key&&label)result.push({key,label,index,branch})
          node.content?.forEach((child,i)=>{
            const next=node.component==='VExpansionPanels'
              ? {node,value:child.props?.value??i,multiple:!!node.props?.multiple,number:node.content.length>1?i+1:0,parent:branch} : branch
            walk(child,next)
          })
        }
        walk(panel)
      })
      return result
    })
    const hits=computed(()=>fields.value.filter(f=>f.label.toLowerCase().includes(term.value.trim().toLowerCase())))
    function bindPanel(node,attr){
      if(node.component!=='VExpansionPanels')return
      attr.modelValue=opened.get(node)
      attr['onUpdate:modelValue']=v=>opened.set(node,v)
    }
    async function jump({key,index,branch}){
      group.value=index
      term.value=''
      for(let b=branch;b;b=b.parent){
        opened.set(b.node,b.multiple?[...new Set([...(opened.get(b.node)||[]),b.value])]:b.value)
      }
      await Vue.nextTick()
      const el=Array.from(container.value?.querySelectorAll('[data-field]')||[]).find(e=>e.dataset.field===key)
      if(!el)return
      el.scrollIntoView({block:'center'})
      el.classList.add('found')
      setTimeout(()=>el.classList.remove('found'),2400)
    }
    return {term,container,hits,jump,bindPanel}
  }
  const Config={
    props,emits,components:{Style,Glyph,Snapshot},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, createElementVNode: _createElementVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, toDisplayString: _toDisplayString, createTextVNode: _createTextVNode, createCommentVNode: _createCommentVNode, vModelText: _vModelText, withDirectives: _withDirectives, renderList: _renderList, Fragment: _Fragment, normalizeClass: _normalizeClass, normalizeStyle: _normalizeStyle, resolveDynamicComponent: _resolveDynamicComponent, createBlock: _createBlock } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")
  const _component_Snapshot = _resolveComponent("Snapshot")

  return (_openBlock(), _createElementBlock("div", { class: "mp-dashboard csl" }, [
    _createVNode(_component_Style),
    _createElementVNode("header", null, [
      _createElementVNode("div", { class: "heading" }, [
        (_openBlock(), _createElementBlock("svg", {
          xmlns: "http://www.w3.org/2000/svg",
          viewBox: "0 0 128 128",
          width: "512",
          height: "512",
          fill: "none",
          "aria-hidden": "true",
          class: "csl-logo"
        }, [
          _createElementVNode("defs", null, [
            _createElementVNode("linearGradient", {
              id: "csl-shell",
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
              id: "csl-jade",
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
              id: "csl-ice",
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
            fill: "url(#csl-shell)"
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
          _createElementVNode("rect", {
            x: "21",
            y: "27",
            width: "86",
            height: "82",
            rx: "17",
            fill: "#081929",
            opacity: ".45"
          }),
          _createElementVNode("rect", {
            x: "21",
            y: "24",
            width: "86",
            height: "81",
            rx: "16",
            fill: "url(#csl-ice)"
          }),
          _createElementVNode("path", {
            d: "M21 49v-9q0-16 16-16h54q16 0 16 16v9Z",
            fill: "url(#csl-jade)"
          }),
          _createElementVNode("g", { "stroke-linecap": "round" }, [
            _createElementVNode("path", {
              d: "M43 21v13M85 21v13",
              stroke: "#164c56",
              "stroke-width": "13"
            }),
            _createElementVNode("path", {
              d: "M43 20v11M85 20v11",
              stroke: "#f4fffa",
              "stroke-width": "8"
            }),
            _createElementVNode("path", {
              d: "M44 75l13 13 27-27",
              stroke: "#0d7469",
              "stroke-width": "11",
              "stroke-linejoin": "round"
            })
          ])
        ])),
        _createElementVNode("div", null, [
          _createTextVNode("站点自动签到"),
          _createElementVNode("small", null, "插件设置　/　" + _toDisplayString(_ctx.model.enabled?'已启用':'已停用'), 1 /* TEXT */)
        ])
      ]),
      _createElementVNode("button", {
        class: "close",
        "aria-label": "关闭",
        title: "关闭",
        onClick: $event => (_ctx.$emit('close'))
      }, [
        _createVNode(_component_Glyph, { name: "close" })
      ], 8 /* PROPS */, ["onClick"])
    ]),
    _createElementVNode("main", null, [
      (_ctx.error)
        ? (_openBlock(), _createElementBlock("p", { key: 0 }, [
            _createTextVNode("未能完整读取配置，已阻止保存。"),
            _createElementVNode("button", { onClick: _ctx.load }, "重试", 8 /* PROPS */, ["onClick"])
          ]))
        : (!_ctx.ready)
          ? (_openBlock(), _createElementBlock("p", { key: 1 }, "正在加载设置…"))
          : (_openBlock(), _createElementBlock("div", { key: 2 }, [
              _createElementVNode("div", { class: "flex" }, [
                _createElementVNode("label", { class: "find" }, [
                  _createVNode(_component_Glyph, { name: "find" }),
                  _withDirectives(_createElementVNode("input", {
                    type: "search",
                    "aria-label": "搜索设置",
                    placeholder: "搜索设置",
                    "onUpdate:modelValue": $event => ((_ctx.term) = $event)
                  }, null, 8 /* PROPS */, ["onUpdate:modelValue"]), [
                    [_vModelText, _ctx.term]
                  ])
                ]),
                _createElementVNode("small", { class: "push full" }, "修改后点击「保存设置」生效")
              ]),
              (_ctx.term.trim())
                ? (_openBlock(), _createElementBlock("div", {
                    key: 0,
                    class: "hits"
                  }, [
                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.hits, (hit) => {
                      return (_openBlock(), _createElementBlock("button", {
                        key: hit.key,
                        onClick: $event => (_ctx.jump(hit))
                      }, [
                        _createTextVNode(_toDisplayString(hit.label), 1 /* TEXT */),
                        _createElementVNode("small", null, _toDisplayString(_ctx.sections[hit.index]) + _toDisplayString(hit.branch?.number?' · 第 '+hit.branch.number+' 项':'') + "　›", 1 /* TEXT */)
                      ], 8 /* PROPS */, ["onClick"]))
                    }), 128 /* KEYED_FRAGMENT */)),
                    (!_ctx.hits.length)
                      ? (_openBlock(), _createElementBlock("p", {
                          key: 0,
                          class: "empty"
                        }, "没有匹配的设置"))
                      : _createCommentVNode("v-if", true)
                  ]))
                : _createCommentVNode("v-if", true),
              _createElementVNode("nav", {
                class: "menu",
                style: _normalizeStyle({'--groups':_ctx.sections.length})
              }, [
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.sections, (s, i) => {
                  return (_openBlock(), _createElementBlock("button", {
                    key: s,
                    class: _normalizeClass({active:_ctx.group===i}),
                    onClick: $event => {_ctx.group=i;_ctx.term=''}
                  }, _toDisplayString(s), 11 /* TEXT, CLASS, PROPS */, ["onClick"]))
                }), 128 /* KEYED_FRAGMENT */))
              ], 4 /* STYLE */),
              _createElementVNode("div", { ref: "container" }, [
                _createElementVNode("div", { class: "form" }, [
                  (_openBlock(), _createBlock(_resolveDynamicComponent(_ctx.Fields), { key: _ctx.group }))
                ]),
                (_ctx.group===0)
                  ? (_openBlock(), _createElementBlock("div", { key: 0 }, [
                      _createElementVNode("small", null, "执行计划 · 北京时间"),
                      (_openBlock(), _createElementBlock(_Fragment, null, _renderList(['sehuatang','chiphell','dian115','xianbao'], (k, i) => {
                        return _createElementVNode("button", {
                          class: "csl-plan",
                          key: k,
                          onClick: $event => (_ctx.group=i+1)
                        }, [
                          _createTextVNode(_toDisplayString(_ctx.sections[i+1]), 1 /* TEXT */),
                          _createElementVNode("small", null, _toDisplayString(_ctx.model.enabled_sites?.includes(k)?_ctx.model[k+'_cron']:'未启用'), 1 /* TEXT */),
                          _createTextVNode("编辑 ")
                        ], 8 /* PROPS */, ["onClick"])
                      }), 64 /* STABLE_FRAGMENT */))
                    ]))
                  : _createCommentVNode("v-if", true),
                (_ctx.group===6)
                  ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                      _createElementVNode("button", {
                        onClick: $event => (_ctx.showCloud=!_ctx.showCloud)
                      }, _toDisplayString(_ctx.showCloud?'收起':'检查已保存的凭据'), 9 /* TEXT, PROPS */, ["onClick"]),
                      (_ctx.showCloud)
                        ? (_openBlock(), _createBlock(_component_Snapshot, {
                            key: 0,
                            api: _ctx.api
                          }, null, 8 /* PROPS */, ["api"]))
                        : _createCommentVNode("v-if", true)
                    ], 64 /* STABLE_FRAGMENT */))
                  : _createCommentVNode("v-if", true)
              ], 512 /* NEED_PATCH */)
            ]))
    ]),
    _createElementVNode("footer", null, [
      (_ctx.show_switch!==false)
        ? (_openBlock(), _createElementBlock("button", {
            key: 0,
            onClick: $event => (_ctx.$emit('switch'))
          }, "查看数据", 8 /* PROPS */, ["onClick"]))
        : _createCommentVNode("v-if", true),
      _createElementVNode("button", {
        class: "primary push",
        disabled: !_ctx.ready,
        onClick: _ctx.save
      }, "保存设置", 8 /* PROPS */, ["disabled", "onClick"])
    ]),
    _createElementVNode("dialog", {
      ref: "confirm",
      "aria-label": "确认设置"
    }, [
      _createElementVNode("header", null, [
        _createElementVNode("b", null, "确认保存"),
        _createElementVNode("button", {
          class: "close",
          "aria-label": "关闭确认",
          onClick: $event => (_ctx.confirm.close())
        }, [
          _createVNode(_component_Glyph, { name: "close" })
        ], 8 /* PROPS */, ["onClick"])
      ]),
      _createElementVNode("section", null, [
        _createTextVNode("账号和凭据变更会在保存后生效，勾选删除的账号会被移除。更新凭据或勾选立即执行时，可能触发相应站点任务。"),
        (_ctx.model.dian115_wheel)
          ? (_openBlock(), _createElementBlock("p", { key: 0 }, "颠影转盘每次消耗 5 积分，每日最多 20 次。"))
          : _createCommentVNode("v-if", true)
      ]),
      _createElementVNode("footer", null, [
        _createElementVNode("button", {
          onClick: $event => (_ctx.confirm.close())
        }, "取消", 8 /* PROPS */, ["onClick"]),
        _createElementVNode("button", {
          class: "primary",
          onClick: _ctx.save
        }, "确认保存", 8 /* PROPS */, ["onClick"])
      ])
    ], 512 /* NEED_PATCH */)
  ]))
}})(),
    setup(p,{emit}){
      emit('layout',{maxWidth:'67rem'})
      const model=reactive({}), panels=ref([]), group=ref(nextSection), showCloud=ref(false)
      nextSection=0
      const error=ref(false), confirm=ref(), ready=ref(false)
      async function load(){
        error.value=false
        try{
          const result=unwrap(await p.api.get('plugin/form/'+p.pluginId))
          const items=result?.conf?.[0]?.content
          if(items?.length!==sections.length||!result?.model||!Object.keys(p.initialConfig||{}).length)throw Error()
          Object.assign(model,JSON.parse(JSON.stringify({...result.model,...p.initialConfig})))
          panels.value=items
          ready.value=true
        }catch{error.value=true}
      }
      onMounted(load)
      const search=useSettingsSearch(panels,group)
      function field(node){
        const attr={...node.props}, type=node.component, k=attr.model
        if(k){
          attr['data-field']=k
          delete attr.model
          attr.modelValue=model[k]
          attr['onUpdate:modelValue']=v=>{model[k]=v}
          if(k.endsWith('_cookie'))attr.type='password'
        }
        search.bindPanel(node,attr)
        const children=()=>node.content?node.content.map(field):node.text
        return type.startsWith('V')?h(resolveComponent(type),attr,node.content||node.text?
          {default:children}:undefined):h(type,attr,children())
      }
      const Fields=()=>field(panels.value[group.value])
      const changes=computed(()=>Object.entries(model).filter(([k,v])=>v&&(
        /_manual_|^sehuatang_edit_|^dian115_extra_delete_/.test(k)||k==='dian115_run_once')))
      function save(){
        if(!ready.value)return
        if(changes.value.length&&!confirm.value.open){confirm.value.showModal();return}
        confirm.value.close()
        emit('save',JSON.parse(JSON.stringify(model)))
      }
      return {...search,model,sections,group,Fields,error,ready,load,confirm,save,showCloud}
    }
  }

  return {Page,Config}
}
