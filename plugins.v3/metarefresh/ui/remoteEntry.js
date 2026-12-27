// Built by tools/metarefresh-ui/build.cjs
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
  const Style = () => h('style', null, ".mp-dashboard {\n  --ink:rgb(var(--v-theme-on-surface,30,43,63));--paper:rgb(var(--v-theme-surface,255,255,255));\n  --line:rgba(var(--v-theme-on-surface,30,43,63),.13);--muted:rgba(var(--v-theme-on-surface,30,43,63),.66);\n  --wash:rgba(var(--v-theme-on-surface,30,43,63),.04);--tint:rgba(39,163,143,.10);\n  --brand:#097b70;--jade:color-mix(in srgb,#14ad95 65%,var(--ink));\n  --warn:color-mix(in srgb,#e08a0a 63%,var(--ink));--red:color-mix(in srgb,#eb535e 75%,var(--ink));\n  background:var(--paper);color:var(--ink);font-size:14px;line-height:1.55;text-align:start;\n  display:flex;flex-direction:column;width:100%;max-height:88vh;max-height:88dvh;overflow:hidden;\n  container:mpdash / inline-size;border-radius:16px;overflow-wrap:anywhere\n}\n.mp-dashboard * {box-sizing:border-box}\n.mp-dashboard :is(.bar,.heading,.find,nav,footer,.signals,.overview,.flex) {display:flex;align-items:center;gap:8px;min-width:0}\n.mp-dashboard :is(nav,footer,.signals,.flex) {flex-wrap:wrap}\n.mp-dashboard header {display:flex;align-items:center;padding:15px 15px 15px 24px;gap:8px;border-bottom:1px solid var(--line);flex:none;font-size:17px}\n.mp-dashboard .heading {font-size:19px;font-weight:700;letter-spacing:.35px;gap:12px}\n.mp-dashboard .heading svg {width:42px;height:42px;flex:none}\n.mp-dashboard small {display:block;font-size:12px;font-weight:400;color:var(--muted)}\n.mp-dashboard .heading small {font-size:11px;letter-spacing:.4px;font-weight:500}\n.mp-dashboard .icon {width:17px;height:17px;flex:none}\n.mp-dashboard :is(.push,.bar,header>b+button,.heading+button) {margin-inline-start:auto}\n.mp-dashboard :is(main,dialog>section) {padding:14px 24px 18px;overflow:auto;overscroll-behavior:contain;min-height:0}\n.mp-dashboard footer {flex:none;padding:12px 24px;border-top:1px solid var(--line);font-size:13px}\n.mp-dashboard :where(button,select,.find):not(:where(.form *)) {\n  display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:36px;padding:8px 12px;\n  font:inherit;font-size:13px;line-height:1.4;font-weight:600;border:1px solid var(--line);border-radius:9px;\n  color:inherit;background:var(--paper);cursor:pointer;max-width:100%;transition:background-color .16s,border-color .16s\n}\n.mp-dashboard :where(button):not(:where(.form *)):disabled {cursor:default;opacity:.5}\n.mp-dashboard :where(button):not(:where(.form *)):not(:disabled):hover {border-color:var(--brand);background:var(--tint)}\n.mp-dashboard :focus-visible {outline:2px solid #38b5a9;outline-offset:2px}\n.mp-dashboard button.primary {background:var(--brand);color:white;border-color:transparent}\n.mp-dashboard button.primary:hover:not(:disabled) {background:#08655d}\n.mp-dashboard button.close {width:42px;height:42px;border:0;padding:0;border-radius:50%;background:transparent;flex:none}\n.mp-dashboard .close .icon {width:23px;height:23px}\n.mp-dashboard button.link,.mp-dashboard nav button.active {background:var(--tint);color:var(--jade);border-color:transparent}\n.mp-dashboard .signals {gap:5px 19px;margin-bottom:14px;font-size:13px}\n.mp-dashboard .signals span:before {content:\"\";display:inline-block;width:8px;height:8px;margin-right:7px;border-radius:50%;background:#e39b46}\n.mp-dashboard .signals .on:before {background:#22b092}\n.mp-dashboard .signals small {margin-left:auto;font-variant-numeric:tabular-nums}\n.mp-dashboard .overview {padding:12px 18px 12px 12px;min-height:144px;border-radius:17px;color:#fff;background:linear-gradient(108deg,#122739,#124852)}\n.mp-dashboard .art {width:20%;max-width:197px;flex:none}\n.mp-dashboard .metrics {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));flex:1;min-width:0}\n.mp-dashboard .metrics button {position:relative;display:grid;justify-content:stretch;gap:3px;border:0;background:transparent;text-align:left;padding:12px 1.95cqw;color:white;font-weight:500}\n.mp-dashboard .metrics button+button:before {content:\"\";position:absolute;left:0;top:18%;height:64%;border-left:1px solid #bde9e82b}\n.mp-dashboard .metrics button:hover:not(:disabled),.mp-dashboard .metrics button.active {background:#a9fff112}\n.mp-dashboard .metrics button.active {box-shadow:inset 0 -2px #63dec8}\n.mp-dashboard .metrics span {display:flex;align-items:center;gap:7px;color:#e0f0f3;font-size:14px}\n.mp-dashboard .metrics .icon {color:#83dccc}\n.mp-dashboard .metrics strong {font-size:30px;font-variant-numeric:tabular-nums;color:white;font-weight:650}\n.mp-dashboard .metrics strong.green {color:#74e7c6}\n.mp-dashboard .metrics strong.warn {color:#ffcf91}\n.mp-dashboard .metrics small {font-size:12px;color:#b3d1d9}\n.mp-dashboard nav {gap:5px;border-bottom:1px solid var(--line);padding:13px 0}\n.mp-dashboard nav button {border-color:transparent;background:transparent;white-space:nowrap}\n.mp-dashboard nav button.active {box-shadow:inset 0 -2px #158d80}\n.mp-dashboard nav em {padding:1px 6px;border-radius:6px;font-size:12px;background:var(--wash);font-style:normal}\n.mp-dashboard .find,.mp-dashboard select:not(:where(.form *)) {font-weight:400;appearance:auto;min-width:0}\n.mp-dashboard .find {flex:1;max-width:360px;color:var(--muted);cursor:text}\n.mp-dashboard .find input {flex:1;min-width:0;font:inherit;border:none;outline:none;background:none;color:var(--ink)}\n.mp-dashboard .find:focus-within {border-color:var(--brand)}\n.mp-dashboard input[type=checkbox]:not(.form *) {width:17px;height:17px;flex:none;appearance:auto;accent-color:var(--brand);vertical-align:middle}\n.mp-dashboard .notice,.mp-dashboard .summary,.mp-dashboard article {background:var(--wash);padding:12px 14px;border-radius:10px;margin:12px 0;font-size:13px}\n.mp-dashboard .notice {color:var(--warn);background:#ea9b3422}\n.mp-dashboard .empty {padding:36px 0;text-align:center;color:var(--muted)}\n.mp-dashboard dialog {margin:auto;width:min(600px,94vw);max-height:85dvh;overflow:auto;color:var(--ink);background:var(--paper);border:1px solid var(--line);padding:0;border-radius:16px;overflow-wrap:anywhere}\n.mp-dashboard dialog[open] {display:flex;flex-direction:column}\n.mp-dashboard dialog::backdrop {background:#0b1e3180}\n.mp-dashboard dialog p {margin-block:10px}\n.mp-dashboard dialog footer {justify-content:flex-end}\n.mp-dashboard .hits button {width:100%;justify-content:space-between;text-align:left;padding:12px;flex-wrap:wrap;border:none;border-bottom:1px solid var(--line)}\n.mp-dashboard .menu {display:grid;grid-template-columns:repeat(var(--groups),minmax(0,1fr));padding:12px 0}\n.mp-dashboard .menu button {padding-inline:2px}\n.mp-dashboard .form {--v-theme-primary:21,141,128;padding-top:16px}\n.mp-dashboard .form>.v-card {border:none;overflow:visible;background:transparent}\n.mp-dashboard .form>.v-card>.v-card-text {padding:6px 4px 0!important}\n.mp-dashboard .form :is(.v-expansion-panel,.v-expansion-panel-title,.v-col,.v-input,.v-chip) {min-width:0;max-width:100%}\n.mp-dashboard .form .v-card-text>.v-row {margin-inline:0}\n.mp-dashboard .form .v-card-text>.v-row>[class*=\"v-col\"] {padding-inline:5px}\n.mp-dashboard .form .v-chip {height:auto;min-height:28px}\n.mp-dashboard .form .v-chip__content {white-space:normal;overflow-wrap:anywhere}\n.mp-dashboard .form [data-field].found {outline:2px solid #24b99f;outline-offset:3px;border-radius:8px}\n@container mpdash (max-width:920px) {\n .mp-dashboard .art {display:none}\n .mp-dashboard .metrics button {padding-inline:3cqw}\n}\n@container mpdash (max-width:760px) {\n .mp-dashboard :is(main,dialog>section,footer) {padding:12px 14px}\n .mp-dashboard header {padding:12px 7px 12px 14px;gap:5px}\n .mp-dashboard .heading {font-size:16px;gap:8px}\n .mp-dashboard .heading svg {width:34px;height:34px}\n .mp-dashboard button.close {width:36px;height:36px}\n .mp-dashboard .bar {gap:5px}\n .mp-dashboard .menu {grid-template-columns:repeat(3,minmax(0,1fr));gap:3px}\n .mp-dashboard .find {max-width:none}\n .mp-dashboard .metrics button {padding-inline:2cqw}\n .mp-dashboard .metrics small {font-size:11px}\n .mp-dashboard .form .v-expansion-panel-text__wrapper {padding-inline:10px}\n .mp-dashboard .form>.v-card>.v-card-text {padding-inline:0!important}\n}\n@container mpdash (max-width:610px) {\n .mp-dashboard .full,.mp-dashboard .metrics small,.mp-dashboard .metrics .icon {display:none}\n .mp-dashboard .signals {font-size:12px;gap:5px 10px;margin-bottom:10px}\n .mp-dashboard .signals small {font-size:11px}\n .mp-dashboard .overview {padding:8px 0;min-height:94px;border-radius:13px}\n .mp-dashboard .metrics span {font-size:12px;justify-content:center}\n .mp-dashboard .metrics button {padding:8px 0;text-align:center;gap:6px}\n .mp-dashboard .metrics strong {font-size:clamp(17px,5.6cqw,23px)}\n .mp-dashboard button:not(:where(.form *,.metrics *,.close)) {padding:7px 9px;font-size:12px}\n .mp-dashboard nav {gap:2px;justify-content:space-between;padding:11px 0}\n .mp-dashboard nav button:not(.form *) {font-size:12px;gap:3px;padding:8px 4px}\n .mp-dashboard nav em {font-size:11px;padding:1px 4px}\n .mp-dashboard small {font-size:11px}\n .mp-dashboard .menu button {white-space:normal}\n}\n@container mpdash (max-width:410px) {\n .mp-dashboard .heading {font-size:15px;gap:6px;letter-spacing:0}\n .mp-dashboard .heading small {font-size:10px;letter-spacing:0}\n .mp-dashboard .heading svg {width:30px;height:30px}\n .mp-dashboard nav em {display:none}\n .mp-dashboard nav button:not(.form *) {padding-inline:3px}\n .mp-dashboard .bar .primary .icon {display:none}\n}\n@container mpdash (max-width:340px) {\n .mp-dashboard .heading {font-size:14px}\n .mp-dashboard .heading svg {width:25px;height:25px}\n .mp-dashboard .metrics span {font-size:11px}\n .mp-dashboard .bar button:not(.form *) {padding-inline:6px}\n}\n.mr .warn {color:var(--red)}\n.mr .green {color:var(--jade)}\n.mr .report {padding:14px 0 0;font-size:13px}\n.mr .report.notice {padding:12px}\n.mr .report>div {flex:1;min-width:min(100%,290px)}\n.mr .report small {margin-top:3px}\n.mr nav+small {margin-top:10px}\n.mr .tools {margin:14px 0;font-size:13px}\n.mr .tools select {max-width:30%}\n.mr .row {display:grid;grid-template-columns:18px minmax(160px,1.65fr) .85fr 1fr 1.1fr 56px;gap:14px;align-items:center;padding:14px 4px;border-top:1px solid var(--line);font-size:13px}\n.mr .row:not(.headings):hover {background:var(--wash)}\n.mr .row.selected {background:var(--tint)}\n.mr .headings {color:var(--muted);font-size:12px;padding-block:8px}\n.mr .entry {display:flex;align-items:center;gap:10px;font-size:14px}\n.mr .cover {flex:none;width:40px;height:42px;background:var(--tint);color:var(--jade);border-radius:11px;display:grid;place-items:center}\n.mr .cover .icon {width:21px;height:21px}\n.mr .cover.Movie {background:#458ad722;color:color-mix(in srgb,#448cd9 74%,var(--ink))}\n.mr .cover.Season,.mr .tag.violet {background:#8964ea20;color:color-mix(in srgb,#9e77eb 75%,var(--ink))}\n.mr .tag {border-radius:6px;font-size:12px;padding:3px 7px;display:inline-block;margin:2px 3px 2px 0;background:#ea9b3422;color:var(--warn)}\n.mr .tag.good {background:var(--tint);color:var(--jade)}\n.mr .line {display:flex;align-items:center;flex-wrap:wrap;gap:12px;padding:16px 0;border-bottom:1px solid var(--line);font-size:13px}\n.mr .line>div:first-child {flex:1;min-width:145px}\n.mr .line>div:nth-child(2) {flex:2;min-width:min(210px,100%)}\n.mr .pages,.mr article .flex,.mr nav+.flex {margin-block:14px;font-size:13px}\n.mr .compact,.mr .narrow {display:none}\n@container mpdash (max-width:800px) {\n .mr .tools select {flex:1;min-width:0;max-width:45%}\n .mr .row {grid-template-columns:18px minmax(0,1fr) minmax(76px,30%);gap:5px 10px;padding:13px 0}\n .mr .row input,.mr .row>span:first-child {grid-row:1/4}\n .mr .row :is(.entry,.lib,.tags) {grid-column:2}\n .mr .row .lib {color:var(--muted);font-size:12px}\n .mr .lib small {display:inline;margin-left:6px}\n .mr .row .state {grid-column:3;grid-row:1/3;font-size:12px}\n .mr .row .link {grid-column:3;grid-row:3;justify-self:end}\n .mr .cover {width:28px;height:28px;border-radius:8px}\n .mr .cover .icon {width:16px;height:16px}\n .mr .headings {display:flex;padding:8px 0;gap:10px}\n .mr .headings>span:not(:first-of-type) {display:none}\n .mr .compact,.mr .narrow {display:inline}\n .mr footer select {max-width:45%}\n}\n@container mpdash (max-width:610px) {\n .mr .tools .find {flex-basis:100%}\n .mr .tools select {padding-inline:5px;max-width:44%}\n .mr .tools {gap:6px}\n .mr .report:not(.notice) .stamp,.mr .report .wide {display:none}\n .mr .report .compact,.mr nav em {display:inline}\n .mr .report.notice .wide {display:inline}\n .mr .report.notice .compact {display:none}\n .mr .report button.push {margin-left:0;margin-right:auto}\n .mr .entry {gap:6px;font-size:13px}\n .mr footer.batch {display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:5px}\n .mr footer select {grid-area:1/1/2/4;width:100%;max-width:100%}\n .mr footer .preview {grid-column:3}\n .mr footer .link {justify-self:start}\n .mr footer small {flex:1}\n .mr .line {gap:8px}\n}\n")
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
    Movie:'M3 5h18v14H3zM7 5v14M17 5v14M3 10h4m10 0h4M3 14h4m10 0h4',
    Series:'M3 6h18v13H3zM8 22h8M8 2l4 4 4-4',
    Season:'M3 9h18v12H3zM5 5h14M8 2h8',
    Episode:'M3 5h18v14H3zM10 9l5 3-5 3z',
    library:'M3 4v16m5-16v16m5-15 5 15M3 8h5M3 17h5M15 9l4-1 3 10-4 2',
  }
  const Glyph = ({name})=>h('svg',{class:'icon',viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    'stroke-width':name==='close'?2.2:1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'},[h('path',{d:paths[name]})])
  const props = ['api','pluginId','initialConfig','show_switch']
  const emits = ['layout','close','save','switch']
  const unwrap = x => x && typeof x.success === 'boolean' && 'data' in x && x.success ? x.data : x
  const root = 'plugin/MetaRefresh/'
  const states={queued:'等待提交',sending:'正在提交',verify:'待复核',uncertain:'结果待核验',complete:'已复核补齐',
    missing:'待补全',protected:'受保护',review:'待确认',failed:'失败',cancelled:'已取消'}
  const labels={Movie:'电影',Series:'剧集',Episode:'单集',Season:'季'}
  const time=ts=>ts?new Date(ts*1000).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}):'—'
  const Page={
    props,emits,components:{Style,Glyph},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, createElementVNode: _createElementVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, createTextVNode: _createTextVNode, createCommentVNode: _createCommentVNode, toDisplayString: _toDisplayString, normalizeClass: _normalizeClass, renderList: _renderList, Fragment: _Fragment, vModelText: _vModelText, withDirectives: _withDirectives, vModelSelect: _vModelSelect, vModelCheckbox: _vModelCheckbox, withModifiers: _withModifiers } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")

  return (_openBlock(), _createElementBlock("div", { class: "mp-dashboard mr" }, [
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
          class: "mr-logo"
        }, [
          _createElementVNode("defs", null, [
            _createElementVNode("linearGradient", {
              id: "mr-shell",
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
              id: "mr-jade",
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
              id: "mr-ice",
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
            fill: "url(#mr-shell)"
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
            x: "33",
            y: "19",
            width: "68",
            height: "38",
            rx: "10",
            fill: "url(#mr-jade)",
            transform: "rotate(10 67 38)"
          }),
          _createElementVNode("rect", {
            x: "16",
            y: "32",
            width: "85",
            height: "64",
            rx: "13",
            stroke: "#113b4a",
            "stroke-width": "5",
            fill: "url(#mr-ice)"
          }),
          _createElementVNode("rect", {
            x: "27",
            y: "44",
            width: "32",
            height: "39",
            rx: "6",
            fill: "#145568"
          }),
          _createElementVNode("path", {
            d: "M39 56l12 8-12 8Z",
            fill: "#a0ffdd"
          }),
          _createElementVNode("path", {
            d: "M70 49h19M70 60h11",
            stroke: "#196078",
            "stroke-width": "6",
            "stroke-linecap": "round"
          }),
          _createElementVNode("circle", {
            cx: "89",
            cy: "88",
            r: "29",
            fill: "#103747"
          }),
          _createElementVNode("path", {
            d: "M105 82a17 17 0 1 0-1 15",
            stroke: "url(#mr-jade)",
            "stroke-width": "8",
            "stroke-linecap": "round"
          }),
          _createElementVNode("path", {
            d: "M112 68l-1 19-19-2Z",
            fill: "#8bf7d6"
          })
        ])),
        _createElementVNode("div", null, [
          _createTextVNode("媒体库元数据刷新"),
          _createElementVNode("small", null, "MoviePilot　/　2.1.0")
        ])
      ]),
      _createElementVNode("div", { class: "bar" }, [
        _createElementVNode("button", {
          disabled: _ctx.busy,
          "aria-label": "刷新状态",
          title: "刷新状态",
          onClick: $event => {_ctx.error='';_ctx.read()}
        }, [
          _createVNode(_component_Glyph, { name: "refresh" }),
          _createElementVNode("span", { class: "full" }, "刷新")
        ], 8 /* PROPS */, ["disabled", "onClick"]),
        (_ctx.show_switch!==false)
          ? (_openBlock(), _createElementBlock("button", {
              key: 0,
              class: "primary",
              onClick: $event => (_ctx.$emit('switch'))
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
            class: "notice",
            role: "alert"
          }, _toDisplayString(_ctx.error), 1 /* TEXT */))
        : _createCommentVNode("v-if", true),
      (_ctx.info)
        ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
            _createElementVNode("div", { class: "signals" }, [
              _createElementVNode("span", {
                class: _normalizeClass({on:_ctx.info.enabled})
              }, _toDisplayString(_ctx.info.enabled?'插件已开启':'插件已关闭'), 3 /* TEXT, CLASS */),
              _createElementVNode("span", {
                class: _normalizeClass({on:_ctx.info.enabled&&_ctx.info.schedule})
              }, _toDisplayString(_ctx.info.enabled&&_ctx.info.schedule?_ctx.info.cron:'未定时'), 3 /* TEXT, CLASS */),
              _createElementVNode("span", {
                class: _normalizeClass({on:_ctx.info.enabled&&_ctx.info.event})
              }, "入库事件" + _toDisplayString(_ctx.info.enabled&&_ctx.info.event?'开启':'关闭'), 3 /* TEXT, CLASS */),
              (_ctx.info.auto_episode)
                ? (_openBlock(), _createElementBlock("small", { key: 0 }, "已配置 Emby 单集自动替换"))
                : _createCommentVNode("v-if", true)
            ]),
            _createElementVNode("section", {
              class: "overview",
              "aria-label": "媒体库概览"
            }, [
              _createElementVNode("div", { class: "metrics" }, [
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.cards, ([name,value,caption,g,color]) => {
                  return (_openBlock(), _createElementBlock("button", {
                    key: g,
                    class: _normalizeClass({active:_ctx.tab===0&&_ctx.group===g}),
                    onClick: $event => (_ctx.switchTab(0,g))
                  }, [
                    _createElementVNode("span", null, [
                      _createVNode(_component_Glyph, {
                        name: ({all:'library',missing:'alert',titles:'text',complete:'done'})[g]
                      }, null, 8 /* PROPS */, ["name"]),
                      _createTextVNode(_toDisplayString(name), 1 /* TEXT */)
                    ]),
                    _createElementVNode("strong", {
                      class: _normalizeClass(color)
                    }, _toDisplayString(value), 3 /* TEXT, CLASS */),
                    _createElementVNode("small", null, _toDisplayString(caption), 1 /* TEXT */)
                  ], 10 /* CLASS, PROPS */, ["onClick"]))
                }), 128 /* KEYED_FRAGMENT */))
              ]),
              (_openBlock(), _createElementBlock("svg", {
                class: "art",
                viewBox: "0 0 224 140",
                fill: "none",
                "aria-hidden": "true"
              }, [
                _createElementVNode("path", {
                  d: "M12 89Q82 3 197 37T73 128",
                  stroke: "#6fcfbf",
                  opacity: ".5",
                  "stroke-dasharray": "4 5"
                }),
                _createElementVNode("g", { transform: "rotate(11 126 68)" }, [
                  _createElementVNode("rect", {
                    x: "64",
                    y: "16",
                    width: "118",
                    height: "90",
                    rx: "10",
                    fill: "#215866",
                    stroke: "#62cab9",
                    "stroke-width": "2"
                  })
                ]),
                _createElementVNode("g", { transform: "rotate(-9 100 73)" }, [
                  _createElementVNode("rect", {
                    x: "35",
                    y: "28",
                    width: "130",
                    height: "88",
                    rx: "11",
                    fill: "#0e3144",
                    stroke: "#79e6c9",
                    "stroke-width": "2"
                  }),
                  _createElementVNode("rect", {
                    x: "47",
                    y: "41",
                    width: "46",
                    height: "62",
                    rx: "6",
                    fill: "#6fd9bd"
                  }),
                  _createElementVNode("path", {
                    d: "M47 85l12-17 11 11 9-8 14 14v12q0 6-6 6H53q-6 0-6-6Z",
                    fill: "#298484"
                  }),
                  _createElementVNode("circle", {
                    cx: "77",
                    cy: "57",
                    r: "7",
                    fill: "#ffe2a5"
                  }),
                  _createElementVNode("path", {
                    d: "M107 50h42",
                    stroke: "#a0f6dd",
                    "stroke-width": "6",
                    "stroke-linecap": "round"
                  }),
                  _createElementVNode("path", {
                    d: "M107 65h32m-32 12h18m-18 12h12",
                    stroke: "#62afb2",
                    "stroke-width": "4",
                    "stroke-linecap": "round"
                  })
                ]),
                _createElementVNode("circle", {
                  cx: "161",
                  cy: "93",
                  r: "34",
                  fill: "#103347",
                  stroke: "#48bfae",
                  "stroke-width": "2"
                }),
                _createElementVNode("path", {
                  d: "M182 89a21 21 0 1 0-3 15m-11-16 15 2 1-15",
                  stroke: "#8af6ce",
                  "stroke-width": "5",
                  "stroke-linejoin": "round",
                  "stroke-linecap": "round"
                }),
                _createElementVNode("path", {
                  d: "M25 27q1 11 11 12-10 1-11 12-1-11-11-12 10-1 11-12",
                  fill: "#ffce8a"
                })
              ]))
            ]),
            _createElementVNode("div", {
              class: _normalizeClass(["flex report", {notice:_ctx.report.failed}])
            }, [
              _createElementVNode("div", { class: "stamp" }, [
                _createElementVNode("b", null, _toDisplayString(_ctx.report.time || '尚未检查') + " · " + _toDisplayString(_ctx.report.trigger||'选择只读检查获取清单'), 1 /* TEXT */),
                _createElementVNode("small", null, _toDisplayString(_ctx.report.summary) + " " + _toDisplayString(_ctx.report.libraries?.some(l=>l.more)?' · 部分库已达单轮上限':''), 1 /* TEXT */),
                (_ctx.report.errors?.length)
                  ? (_openBlock(), _createElementBlock("span", { key: 0 }, _toDisplayString(_ctx.report.errors[0]), 1 /* TEXT */))
                  : _createCommentVNode("v-if", true)
              ]),
              _createElementVNode("button", {
                class: "link push",
                "aria-label": "查看诊断",
                onClick: $event => (_ctx.switchTab(2))
              }, [
                _createElementVNode("span", { class: "wide" }, "查看诊断 ›"),
                _createElementVNode("span", { class: "compact" }, _toDisplayString(_ctx.report.time||'查看诊断') + " ›", 1 /* TEXT */)
              ], 8 /* PROPS */, ["onClick"]),
              _createElementVNode("button", {
                disabled: !_ctx.info.enabled||_ctx.posting||!!_ctx.info.progress,
                title: "读取媒体库并更新本地清单，不提交刷新",
                onClick: $event => (_ctx.act('audit'))
              }, [
                _createVNode(_component_Glyph, { name: "find" }),
                _createTextVNode("只读检查")
              ], 8 /* PROPS */, ["disabled", "onClick"])
            ], 2 /* CLASS */),
            (_ctx.info.progress||_ctx.note)
              ? (_openBlock(), _createElementBlock("div", {
                  key: 0,
                  role: "status",
                  class: "summary green"
                }, _toDisplayString(_ctx.info.progress||_ctx.note), 1 /* TEXT */))
              : _createCommentVNode("v-if", true),
            _createElementVNode("nav", null, [
              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.panels, (n, i) => {
                return (_openBlock(), _createElementBlock("button", {
                  key: n,
                  class: _normalizeClass({active:_ctx.tab===i}),
                  onClick: $event => (_ctx.switchTab(i))
                }, [
                  _createTextVNode(_toDisplayString(i===3&&_ctx.info.paused?'队列暂停':n), 1 /* TEXT */),
                  (i===3&&_ctx.queue)
                    ? (_openBlock(), _createElementBlock("em", { key: 0 }, _toDisplayString(_ctx.queue), 1 /* TEXT */))
                    : _createCommentVNode("v-if", true)
                ], 10 /* CLASS, PROPS */, ["onClick"]))
              }), 128 /* KEYED_FRAGMENT */))
            ]),
            (_ctx.tab===0||_ctx.tab===3)
              ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                  (_ctx.tab===3)
                    ? (_openBlock(), _createElementBlock("div", {
                        key: 0,
                        class: "flex summary"
                      }, [
                        _createElementVNode("span", null, _toDisplayString(_ctx.info.paused?'已暂停提交':'队列已启用') + " · 入库 " + _toDisplayString(_ctx.info.counts.events) + " · 等待 " + _toDisplayString(_ctx.info.counts.queued||0) + " · 待复核 " + _toDisplayString((_ctx.info.counts.verify||0)+(_ctx.info.counts.uncertain||0)), 1 /* TEXT */),
                        _createElementVNode("button", {
                          class: "push",
                          onClick: $event => (_ctx.act(_ctx.info.paused?'resume':'pause'))
                        }, _toDisplayString(_ctx.info.paused?'继续':'暂停'), 9 /* TEXT, PROPS */, ["onClick"]),
                        _createElementVNode("button", {
                          disabled: !_ctx.queue&&!_ctx.info.progress,
                          onClick: $event => (_ctx.show('cancel'))
                        }, "取消队列", 8 /* PROPS */, ["disabled", "onClick"]),
                        _createElementVNode("small", null, "已提交只表示服务器已接收。复核会重新读取数据，暂停或取消不会停止复核。")
                      ]))
                    : _createCommentVNode("v-if", true),
                  (_ctx.tab===0&&_ctx.info.rows.some(r=>r.kind==='Episode'&&_ctx.chosen.includes(r.id)))
                    ? (_openBlock(), _createElementBlock("small", { key: 1 }, "「仅补缺失」会保留已有标题。占位标题或补缺后仍无简介的 Emby 单集，可选「替换元数据，保留图片」，确认后会覆盖已有文字。"))
                    : _createCommentVNode("v-if", true),
                  _createElementVNode("div", { class: "flex tools" }, [
                    _createElementVNode("label", { class: "find" }, [
                      _createVNode(_component_Glyph, { name: "find" }),
                      _withDirectives(_createElementVNode("input", {
                        type: "search",
                        placeholder: "搜索片名或集号",
                        "aria-label": "搜索",
                        "onUpdate:modelValue": $event => ((_ctx.query) = $event),
                        onInput: _ctx.search
                      }, null, 40 /* PROPS, NEED_HYDRATION */, ["onUpdate:modelValue", "onInput"]), [
                        [_vModelText, _ctx.query]
                      ])
                    ]),
                    _withDirectives(_createElementVNode("select", {
                      "onUpdate:modelValue": $event => ((_ctx.lib) = $event),
                      "aria-label": "媒体库",
                      onChange: _ctx.search
                    }, [
                      _createElementVNode("option", { value: "" }, "全部媒体库"),
                      (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.report.libraries, (l) => {
                        return (_openBlock(), _createElementBlock("option", {
                          key: l.key,
                          value: l.key
                        }, _toDisplayString(l.server) + " · " + _toDisplayString(l.name), 9 /* TEXT, PROPS */, ["value"]))
                      }), 128 /* KEYED_FRAGMENT */))
                    ], 40 /* PROPS, NEED_HYDRATION */, ["onUpdate:modelValue", "onChange"]), [
                      [_vModelSelect, _ctx.lib]
                    ]),
                    (_ctx.tab===0)
                      ? _withDirectives((_openBlock(), _createElementBlock("select", {
                          key: 0,
                          "onUpdate:modelValue": $event => ((_ctx.group) = $event),
                          "aria-label": "结果筛选",
                          onChange: _ctx.search
                        }, [
                          _createElementVNode("option", { value: "missing" }, "待处理"),
                          _createElementVNode("option", { value: "titles" }, "占位标题"),
                          _createElementVNode("option", { value: "protected" }, "受保护"),
                          _createElementVNode("option", { value: "failed" }, "失败"),
                          _createElementVNode("option", { value: "complete" }, "已复核补齐"),
                          _createElementVNode("option", { value: "all" }, "全部记录")
                        ], 40 /* PROPS, NEED_HYDRATION */, ["onUpdate:modelValue", "onChange"])), [
                          [_vModelSelect, _ctx.group]
                        ])
                      : _createCommentVNode("v-if", true),
                    _createElementVNode("small", { class: "push" }, "共 " + _toDisplayString(_ctx.info.total) + " 项", 1 /* TEXT */)
                  ]),
                  (_ctx.info.rows.length)
                    ? (_openBlock(), _createElementBlock("div", {
                        key: 2,
                        class: "row headings"
                      }, [
                        (_ctx.tab===0)
                          ? _withDirectives((_openBlock(), _createElementBlock("input", {
                              key: 0,
                              type: "checkbox",
                              "onUpdate:modelValue": $event => ((_ctx.all) = $event),
                              disabled: !_ctx.available.length,
                              "aria-label": "全选本页"
                            }, null, 8 /* PROPS */, ["onUpdate:modelValue", "disabled"])), [
                              [_vModelCheckbox, _ctx.all]
                            ])
                          : (_openBlock(), _createElementBlock("span", { key: 1 })),
                        _createElementVNode("span", null, [
                          (_ctx.tab===0)
                            ? (_openBlock(), _createElementBlock("span", {
                                key: 0,
                                class: "narrow"
                              }, "全选本页 · "))
                            : _createCommentVNode("v-if", true),
                          _createTextVNode("作品与集号")
                        ]),
                        _createElementVNode("span", null, "媒体库"),
                        _createElementVNode("span", null, "检查结果"),
                        _createElementVNode("span", null, "处理状态"),
                        _createElementVNode("span", null, "操作")
                      ]))
                    : _createCommentVNode("v-if", true),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.info.rows, (r) => {
                    return (_openBlock(), _createElementBlock("div", {
                      key: r.id,
                      class: _normalizeClass(["row", {selected:_ctx.tab===0&&_ctx.chosen.includes(r.id)}])
                    }, [
                      (_ctx.tab===0)
                        ? _withDirectives((_openBlock(), _createElementBlock("input", {
                            key: 0,
                            type: "checkbox",
                            "onUpdate:modelValue": $event => ((_ctx.chosen) = $event),
                            disabled: !_ctx.pickable(r),
                            value: r.id,
                            "aria-label": '选择 '+r.label
                          }, null, 8 /* PROPS */, ["onUpdate:modelValue", "disabled", "value", "aria-label"])), [
                            [_vModelCheckbox, _ctx.chosen]
                          ])
                        : (_openBlock(), _createElementBlock("span", { key: 1 })),
                      _createElementVNode("div", { class: "entry" }, [
                        _createElementVNode("div", {
                          class: _normalizeClass(["cover", r.kind]),
                          title: _ctx.labels[r.kind]
                        }, [
                          _createVNode(_component_Glyph, {
                            name: r.kind
                          }, null, 8 /* PROPS */, ["name"])
                        ], 10 /* CLASS, PROPS */, ["title"]),
                        _createElementVNode("b", null, _toDisplayString(r.label), 1 /* TEXT */)
                      ]),
                      _createElementVNode("div", { class: "lib" }, [
                        _createTextVNode(_toDisplayString(r.library), 1 /* TEXT */),
                        _createElementVNode("small", null, _toDisplayString(r.server), 1 /* TEXT */)
                      ]),
                      _createElementVNode("div", { class: "tags" }, [
                        (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(r.gaps.split('、').filter(Boolean), (gap) => {
                          return (_openBlock(), _createElementBlock("span", {
                            key: gap,
                            class: _normalizeClass(["tag", {violet:gap==='占位标题'}])
                          }, _toDisplayString(gap), 3 /* TEXT, CLASS */))
                        }), 128 /* KEYED_FRAGMENT */)),
                        _createTextVNode(_toDisplayString(r.gaps?'':'未检测到缺项'), 1 /* TEXT */)
                      ]),
                      _createElementVNode("div", {
                        class: _normalizeClass(["state", {green:r.state==='complete',warn:r.state==='failed'}])
                      }, [
                        _createTextVNode(_toDisplayString(_ctx.states[r.state]), 1 /* TEXT */),
                        _createElementVNode("small", null, _toDisplayString(r.reason), 1 /* TEXT */),
                        (r.due&&['verify','uncertain'].includes(r.state))
                          ? (_openBlock(), _createElementBlock("small", { key: 0 }, "下次复核 " + _toDisplayString(_ctx.time(r.due)), 1 /* TEXT */))
                          : _createCommentVNode("v-if", true)
                      ], 2 /* CLASS */),
                      _createElementVNode("button", {
                        class: "link",
                        onClick: $event => (_ctx.show('detail',r))
                      }, "详情", 8 /* PROPS */, ["onClick"])
                    ], 2 /* CLASS */))
                  }), 128 /* KEYED_FRAGMENT */)),
                  (!_ctx.info.rows.length)
                    ? (_openBlock(), _createElementBlock("div", {
                        key: 3,
                        class: "empty"
                      }, _toDisplayString(_ctx.tab===3?'暂无匹配的队列条目':_ctx.report.failed?'查库异常，请查看诊断':'当前条件下没有记录'), 1 /* TEXT */))
                    : _createCommentVNode("v-if", true),
                  _createElementVNode("div", { class: "flex pages" }, [
                    _createElementVNode("small", { class: "full" }, "保留最近 90 天的条目状态 · 每页 12 项"),
                    _createElementVNode("button", {
                      class: "push",
                      disabled: _ctx.page<=1,
                      onClick: $event => {_ctx.page--;_ctx.read()}
                    }, "上一页", 8 /* PROPS */, ["disabled", "onClick"]),
                    _createTextVNode(_toDisplayString(_ctx.page) + " / " + _toDisplayString(Math.max(1,Math.ceil(_ctx.info.total/12))) + " ", 1 /* TEXT */),
                    _createElementVNode("button", {
                      disabled: _ctx.page*12>=_ctx.info.total,
                      onClick: $event => {_ctx.page++;_ctx.read()}
                    }, "下一页", 8 /* PROPS */, ["disabled", "onClick"])
                  ])
                ], 64 /* STABLE_FRAGMENT */))
              : _createCommentVNode("v-if", true),
            (_ctx.tab===1)
              ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.info.history.slice((_ctx.historyPage-1)*10,_ctx.historyPage*10), (h) => {
                    return (_openBlock(), _createElementBlock("div", { class: "line" }, [
                      _createElementVNode("div", null, [
                        _createElementVNode("b", null, _toDisplayString(h.time) + " · " + _toDisplayString(h.trigger), 1 /* TEXT */),
                        _createElementVNode("small", null, _toDisplayString(h.mode) + " · " + _toDisplayString(h.duration_s??'—') + " 秒", 1 /* TEXT */)
                      ]),
                      _createElementVNode("div", null, [
                        _createTextVNode(_toDisplayString(h.summary), 1 /* TEXT */),
                        (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(h.errors, (msg) => {
                          return (_openBlock(), _createElementBlock("small", { class: "warn" }, _toDisplayString(msg), 1 /* TEXT */))
                        }), 256 /* UNKEYED_FRAGMENT */))
                      ]),
                      _createElementVNode("span", {
                        class: _normalizeClass(["tag", {good:!h.failed}])
                      }, _toDisplayString(h.failed?'异常':h.audit?'只读':h.queued?'排队中':h.refreshed?'已提交':h.scanned==null?'旧版无扫描量':'无提交'), 3 /* TEXT, CLASS */)
                    ]))
                  }), 256 /* UNKEYED_FRAGMENT */)),
                  _createElementVNode("div", { class: "flex pages" }, [
                    _createElementVNode("small", null, "共 " + _toDisplayString(_ctx.info.history.length) + " 次", 1 /* TEXT */),
                    _createElementVNode("button", {
                      onClick: $event => (_ctx.show('history'))
                    }, "清空历史", 8 /* PROPS */, ["onClick"]),
                    _createElementVNode("button", {
                      class: "push",
                      disabled: _ctx.historyPage<=1,
                      onClick: $event => (_ctx.historyPage--)
                    }, "上一页", 8 /* PROPS */, ["disabled", "onClick"]),
                    _createTextVNode(_toDisplayString(_ctx.historyPage), 1 /* TEXT */),
                    _createElementVNode("button", {
                      disabled: _ctx.historyPage*10>=_ctx.info.history.length,
                      onClick: $event => (_ctx.historyPage++)
                    }, "下一页", 8 /* PROPS */, ["disabled", "onClick"])
                  ])
                ], 64 /* STABLE_FRAGMENT */))
              : _createCommentVNode("v-if", true),
            (_ctx.tab===2)
              ? (_openBlock(), _createElementBlock(_Fragment, { key: 3 }, [
                  _createElementVNode("div", { class: "flex" }, [
                    _createElementVNode("small", null, "按库重置只影响对应库的记录"),
                    _createElementVNode("button", {
                      class: "push",
                      onClick: $event => (_ctx.show('cooldown'))
                    }, "重置全部冷却与游标", 8 /* PROPS */, ["onClick"])
                  ]),
                  (!_ctx.report.time)
                    ? (_openBlock(), _createElementBlock("p", { key: 0 }, "请先运行只读检查。"))
                    : _createCommentVNode("v-if", true),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.report.errors, (e) => {
                    return (_openBlock(), _createElementBlock("p", { class: "notice" }, _toDisplayString(e), 1 /* TEXT */))
                  }), 256 /* UNKEYED_FRAGMENT */)),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.report.libraries, (l) => {
                    return (_openBlock(), _createElementBlock("div", {
                      key: l.key,
                      class: "line"
                    }, [
                      _createElementVNode("div", null, [
                        _createElementVNode("b", null, _toDisplayString(l.name), 1 /* TEXT */),
                        _createElementVNode("small", null, _toDisplayString(l.server), 1 /* TEXT */)
                      ]),
                      _createElementVNode("div", null, [
                        _createTextVNode(_toDisplayString(l.error||('扫描 '+l.scanned+' 项 · 缺失 '+l.missing+' 项')), 1 /* TEXT */),
                        (l.more)
                          ? (_openBlock(), _createElementBlock("small", { key: 0 }, "已达上限，还有未检查的条目"))
                          : _createCommentVNode("v-if", true)
                      ]),
                      _createElementVNode("button", {
                        onClick: $event => (_ctx.inspectLib(l))
                      }, "查看缺项", 8 /* PROPS */, ["onClick"]),
                      _createElementVNode("button", {
                        onClick: $event => (_ctx.show('reset',l))
                      }, "重置进度", 8 /* PROPS */, ["onClick"])
                    ]))
                  }), 128 /* KEYED_FRAGMENT */)),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.info.plex, (server) => {
                    return (_openBlock(), _createElementBlock("div", { class: "line" }, [
                      _createElementVNode("b", null, "Plex · " + _toDisplayString(server), 1 /* TEXT */),
                      _createElementVNode("button", {
                        onClick: $event => (_ctx.show('plex',server))
                      }, "刷新整库", 8 /* PROPS */, ["onClick"])
                    ]))
                  }), 256 /* UNKEYED_FRAGMENT */))
                ], 64 /* STABLE_FRAGMENT */))
              : _createCommentVNode("v-if", true)
          ], 64 /* STABLE_FRAGMENT */))
        : (_ctx.busy)
          ? (_openBlock(), _createElementBlock("p", { key: 2 }, "正在读取本地记录…"))
          : _createCommentVNode("v-if", true)
    ]),
    (_ctx.info)
      ? (_openBlock(), _createElementBlock("footer", {
          key: 0,
          class: _normalizeClass({batch:_ctx.tab===0})
        }, [
          (_ctx.tab===0)
            ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
                _createElementVNode("span", null, "已选 " + _toDisplayString(_ctx.chosen.length) + " 项", 1 /* TEXT */),
                (_ctx.chosen.length)
                  ? (_openBlock(), _createElementBlock("button", {
                      key: 0,
                      class: "link",
                      onClick: $event => (_ctx.chosen=[])
                    }, "清空选择", 8 /* PROPS */, ["onClick"]))
                  : _createCommentVNode("v-if", true),
                _withDirectives(_createElementVNode("select", {
                  class: "push",
                  "onUpdate:modelValue": $event => ((_ctx.mode) = $event),
                  "aria-label": "补全方式"
                }, [
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.info.modes, (v, k) => {
                    return (_openBlock(), _createElementBlock("option", {
                      key: k,
                      value: k
                    }, _toDisplayString(v), 9 /* TEXT, PROPS */, ["value"]))
                  }), 128 /* KEYED_FRAGMENT */))
                ], 8 /* PROPS */, ["onUpdate:modelValue"]), [
                  [_vModelSelect, _ctx.mode]
                ]),
                _createElementVNode("button", {
                  class: "primary preview",
                  disabled: !_ctx.info.enabled||_ctx.posting||!_ctx.chosen.length,
                  onClick: $event => (_ctx.act('preview',{ids:_ctx.chosen,mode: _ctx.mode}))
                }, "预览补全方案", 8 /* PROPS */, ["disabled", "onClick"])
              ], 64 /* STABLE_FRAGMENT */))
            : (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
                _createElementVNode("small", null, "按设置检查并排队，跳过锁定条目"),
                _createElementVNode("button", {
                  class: "primary push",
                  disabled: !_ctx.info.enabled||!!_ctx.info.progress,
                  onClick: $event => (_ctx.show('run'))
                }, "执行一次补缺", 8 /* PROPS */, ["disabled", "onClick"])
              ], 64 /* STABLE_FRAGMENT */))
        ], 2 /* CLASS */))
      : _createCommentVNode("v-if", true),
    _createElementVNode("dialog", {
      ref: "dialog",
      onCancel: _withModifiers(_ctx.hide, ["prevent"]),
      "aria-label": "操作详情"
    }, [
      _createElementVNode("header", null, [
        _createElementVNode("b", null, _toDisplayString(({plan:'确认影响范围',history:'清空历史记录',cooldown:'确认全部重置',detail:'条目详情',run:'按设置执行补缺',cancel:'取消待处理任务',plex:'确认刷新 Plex 整库',reset:'重置媒体库进度'})[_ctx.modal]), 1 /* TEXT */),
        _createElementVNode("button", {
          class: "close",
          "aria-label": "关闭详情",
          onClick: _ctx.hide
        }, [
          _createVNode(_component_Glyph, { name: "close" })
        ], 8 /* PROPS */, ["onClick"])
      ]),
      _createElementVNode("section", null, [
        (_ctx.modal==='plan')
          ? (_openBlock(), _createElementBlock(_Fragment, { key: 0 }, [
              _createElementVNode("h3", null, _toDisplayString(_ctx.ticket.mode) + " · " + _toDisplayString(_ctx.ticket.count) + " 项", 1 /* TEXT */),
              _createElementVNode("p", null, _toDisplayString(_ctx.ticket.libraries.join('、')), 1 /* TEXT */),
              _createElementVNode("p", null, "检测结果 · " + _toDisplayString(_ctx.ticket.fields.join('、')||'无缺项'), 1 /* TEXT */),
              (_ctx.ticket.strategy==='emby_episode')
                ? (_openBlock(), _createElementBlock("p", {
                    key: 0,
                    class: "notice"
                  }, "与 Emby 单集手动「替换全部元数据」一致。将重新获取整集元数据，可能覆盖手工编辑的标题、简介等。仅补缺图，保留已有图片、缩略图和片头标记。"))
                : (_openBlock(), _createElementBlock("p", {
                    key: 1,
                    class: "notice"
                  }, "服务器按文字或图片类别执行，无法限定到单一字段。" + _toDisplayString(_ctx.ticket.risk?'已有内容可能被替换，手动编辑也会受影响。':'保留已有内容，占位标题等需另行确认替换。'), 1 /* TEXT */)),
              (_ctx.ticket.risk)
                ? (_openBlock(), _createElementBlock("label", { key: 2 }, [
                    _withDirectives(_createElementVNode("input", {
                      type: "checkbox",
                      "onUpdate:modelValue": $event => ((_ctx.accept) = $event)
                    }, null, 8 /* PROPS */, ["onUpdate:modelValue"]), [
                      [_vModelCheckbox, _ctx.accept]
                    ]),
                    _createTextVNode(" 我确认覆盖所选条目的" + _toDisplayString(_ctx.ticket.strategy==='emby_episode'?'全部文字元数据':_ctx.ticket.mode.slice(2)), 1 /* TEXT */)
                  ]))
                : _createCommentVNode("v-if", true)
            ], 64 /* STABLE_FRAGMENT */))
          : _createCommentVNode("v-if", true),
        (_ctx.modal==='detail')
          ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
              _createElementVNode("h3", null, _toDisplayString(_ctx.item.label), 1 /* TEXT */),
              _createElementVNode("p", null, _toDisplayString(_ctx.item.server) + " · " + _toDisplayString(_ctx.item.library) + " · " + _toDisplayString(_ctx.labels[_ctx.item.kind]), 1 /* TEXT */),
              _createElementVNode("p", null, [
                _createTextVNode("缺项 · " + _toDisplayString(_ctx.item.gaps||'无'), 1 /* TEXT */),
                _createElementVNode("br"),
                _createTextVNode("状态 · " + _toDisplayString(_ctx.states[_ctx.item.state]) + " · " + _toDisplayString(_ctx.item.reason), 1 /* TEXT */),
                _createElementVNode("br"),
                _createTextVNode("策略 · " + _toDisplayString(_ctx.info.modes[_ctx.item.mode]), 1 /* TEXT */)
              ]),
              _createElementVNode("small", null, "最近更新 " + _toDisplayString(_ctx.time(_ctx.item.stamp)), 1 /* TEXT */),
              (_ctx.item.due&&['queued','verify','uncertain'].includes(_ctx.item.state))
                ? (_openBlock(), _createElementBlock("small", { key: 0 }, "预计下次处理 " + _toDisplayString(_ctx.time(_ctx.item.due)), 1 /* TEXT */))
                : _createCommentVNode("v-if", true)
            ], 64 /* STABLE_FRAGMENT */))
          : _createCommentVNode("v-if", true),
        (_ctx.modal==='history')
          ? (_openBlock(), _createElementBlock("p", { key: 2 }, "将删除所有任务历史和累计统计，保留缺项清单、队列及本轮诊断。"))
          : _createCommentVNode("v-if", true),
        (_ctx.modal==='cooldown')
          ? (_openBlock(), _createElementBlock("p", { key: 3 }, "清除所有库的冷却记录并从头巡检。已提交且待复核的任务会保留。"))
          : _createCommentVNode("v-if", true),
        (_ctx.modal==='cancel')
          ? (_openBlock(), _createElementBlock("p", { key: 4 }, "移除待提交的入库事件和补全任务，保留已经提交的请求、复核记录及媒体文件。"))
          : _createCommentVNode("v-if", true),
        (_ctx.modal==='run')
          ? (_openBlock(), _createElementBlock("p", { key: 5 }, "即将检查设置中指定的范围，符合规则的条目将自动向媒体服务器提交补缺。"))
          : _createCommentVNode("v-if", true),
        (_ctx.modal==='reset')
          ? (_openBlock(), _createElementBlock("p", { key: 6 }, "清除「" + _toDisplayString(_ctx.item.name) + "」的巡检游标和已记录条目的冷却时间。保留队列和历史。", 1 /* TEXT */))
          : _createCommentVNode("v-if", true),
        (_ctx.modal==='plex')
          ? (_openBlock(), _createElementBlock("p", { key: 7 }, _toDisplayString(_ctx.item) + " 将触发根媒体库刷新，影响所有库。此操作不应用筛选条件，也不提供逐项复核。", 1 /* TEXT */))
          : _createCommentVNode("v-if", true)
      ]),
      _createElementVNode("footer", null, [
        _createElementVNode("button", { onClick: _ctx.hide }, _toDisplayString(_ctx.modal==='detail'?'返回':'取消'), 9 /* TEXT, PROPS */, ["onClick"]),
        (_ctx.modal!=='detail')
          ? (_openBlock(), _createElementBlock("button", {
              key: 0,
              class: "primary push",
              disabled: _ctx.posting||(_ctx.modal==='plan'&&_ctx.ticket.risk&&!_ctx.accept),
              onClick: _ctx.confirm
            }, _toDisplayString(_ctx.modal==='plan'?'加入队列':'确认操作'), 9 /* TEXT, PROPS */, ["disabled", "onClick"]))
          : _createCommentVNode("v-if", true)
      ])
    ], 40 /* PROPS, NEED_HYDRATION */, ["onCancel"])
  ]))
}})(),
    setup(p,{emit}){
      emit('layout',{maxWidth:'72rem'})
      const info=ref(),busy=ref(false),error=ref(''),note=ref(''),posting=ref(false)
      const dialog=ref(),modal=ref(''),item=ref(),mode=ref('missing'),ticket=ref(),accept=ref(false)
      const tab=ref(0),group=ref('missing'),page=ref(1),query=ref(''),lib=ref(''),historyPage=ref(1)
      const chosen=ref([]), pickable=r=>!['protected','complete','queued','verify','uncertain','sending'].includes(r.state)
      const available=computed(()=>info.value?.rows.filter(pickable).map(r=>r.id)||[])
      const queue=computed(()=>['queued','verify','sending','uncertain','events'].reduce((n,k)=>n+(info.value?.counts[k]||0),0))
      const report=computed(()=>info.value?.report||{})
      const panels=['缺项清单','任务记录','媒体库','处理队列']
      const cards=computed(()=>{
        const c=info.value.counts
        return [['最近检查',report.value.scanned?.toLocaleString('zh-CN')??'—','本轮缺项 '+(report.value.missing??'—'),'all',''],
          ['待处理',['missing','review','failed','protected','cancelled'].reduce((n,k)=>n+(c[k]||0),0),'含受保护与待确认','missing','warn'],
          ['占位标题',c.titles||0,info.value.auto_episode?'Emby 单集自动处理':'覆盖文字需确认','titles','purple'],['已复核补齐',c.complete||0,'保留期内最新结果','complete','green']]
      })
      const all=computed({get:()=>available.value.length>0&&available.value.every(x=>chosen.value.includes(x)),
        set:v=>{chosen.value=v?[...new Set([...chosen.value,...available.value])]:chosen.value.filter(x=>!available.value.includes(x))}})
      let timer,seq=0,closed=false
      async function read(){
        clearTimeout(timer)
        const id=++seq
        busy.value=true
        try{
          const result=unwrap(await p.api.get(root+'dashboard',{params:{group:tab.value===3?'active':group.value,
            lib:lib.value,query:query.value,page:page.value}}))
          if(id!==seq)return
          if(!result?.counts)throw Error()
          info.value=result;page.value=result.page
          if(!result.progress&&note.value.startsWith('已经启动'))note.value=''
          if(result.history.length<=(historyPage.value-1)*10)historyPage.value=1
        }catch{error.value='读取状态失败，请重试'}
        finally{
          if(id===seq){
            busy.value=false
            if(!closed&&(info.value?.progress||queue.value>0))timer=setTimeout(read,info.value.progress?2000:8000)
          }
        }
      }
      onMounted(read)
      onUnmounted(()=>{closed=true;clearTimeout(timer)})
      function switchTab(i,g='missing'){
        tab.value=i;group.value=g;page.value=historyPage.value=1;lib.value=query.value='';read()
      }
      function search(){page.value=1;clearTimeout(timer);timer=setTimeout(read,260)}
      function show(kind,r){
        modal.value=kind;item.value=r;accept.value=false
        dialog.value.showModal()
      }
      function hide(){dialog.value.close();modal.value=''}
      async function act(action,args={}){
        if(posting.value)return
        error.value=note.value='';posting.value=true
        try{
          const r=await p.api.post(root+'action',{action,...args})
          if(!r?.success){hide();error.value=r?.message||'操作未完成';return}
          if(action==='preview'){ticket.value=r;show('plan');return}
          hide()
          if(action==='enqueue'){
            chosen.value=[];mode.value='missing';note.value='已加入队列，提交后会再读取媒体库，核对实际补全结果'
            switchTab(3);return
          }
          if(action==='audit'||action==='run'){
            chosen.value=[];note.value='已经启动，进度与检查结果会自动更新'
            tab.value=0;page.value=1;group.value='missing';query.value=lib.value=''
          }else note.value='操作已受理'
          await read()
        }catch{hide();error.value='未收到确认，请刷新并核对任务状态'}
        finally{posting.value=false}
      }
      const confirm=()=>{
        const op=modal.value
        if(op==='plan')return act('enqueue',{ticket:ticket.value.ticket,confirm:ticket.value.risk?'overwrite':''})
        return act(op,{confirm:op,key:item.value?.key,server:op==='plex'?item.value:''})
      }
      const inspectLib=r=>{tab.value=0;group.value='missing';page.value=1;query.value='';lib.value=r.key;read()}
      return {info,busy,error,note,posting,dialog,modal,item,mode,ticket,accept,tab,group,page,query,lib,historyPage,
        chosen,pickable,available,queue,report,panels,cards,all,read,switchTab,search,show,hide,act,confirm,inspectLib,
        states,labels,time}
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
    props,emits,components:{Style,Glyph},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, createElementVNode: _createElementVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, toDisplayString: _toDisplayString, createTextVNode: _createTextVNode, createCommentVNode: _createCommentVNode, vModelText: _vModelText, withDirectives: _withDirectives, renderList: _renderList, Fragment: _Fragment, normalizeClass: _normalizeClass, normalizeStyle: _normalizeStyle, resolveDynamicComponent: _resolveDynamicComponent, createBlock: _createBlock, vModelSelect: _vModelSelect } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")

  return (_openBlock(), _createElementBlock("div", { class: "mp-dashboard mr" }, [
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
          class: "mr-logo"
        }, [
          _createElementVNode("defs", null, [
            _createElementVNode("linearGradient", {
              id: "mr-shell",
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
              id: "mr-jade",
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
              id: "mr-ice",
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
            fill: "url(#mr-shell)"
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
            x: "33",
            y: "19",
            width: "68",
            height: "38",
            rx: "10",
            fill: "url(#mr-jade)",
            transform: "rotate(10 67 38)"
          }),
          _createElementVNode("rect", {
            x: "16",
            y: "32",
            width: "85",
            height: "64",
            rx: "13",
            stroke: "#113b4a",
            "stroke-width": "5",
            fill: "url(#mr-ice)"
          }),
          _createElementVNode("rect", {
            x: "27",
            y: "44",
            width: "32",
            height: "39",
            rx: "6",
            fill: "#145568"
          }),
          _createElementVNode("path", {
            d: "M39 56l12 8-12 8Z",
            fill: "#a0ffdd"
          }),
          _createElementVNode("path", {
            d: "M70 49h19M70 60h11",
            stroke: "#196078",
            "stroke-width": "6",
            "stroke-linecap": "round"
          }),
          _createElementVNode("circle", {
            cx: "89",
            cy: "88",
            r: "29",
            fill: "#103747"
          }),
          _createElementVNode("path", {
            d: "M105 82a17 17 0 1 0-1 15",
            stroke: "url(#mr-jade)",
            "stroke-width": "8",
            "stroke-linecap": "round"
          }),
          _createElementVNode("path", {
            d: "M112 68l-1 19-19-2Z",
            fill: "#8bf7d6"
          })
        ])),
        _createElementVNode("div", null, [
          _createTextVNode("媒体库元数据刷新"),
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
            _createTextVNode(_toDisplayString(_ctx.error) + " ", 1 /* TEXT */),
            _createElementVNode("button", { onClick: _ctx.load }, "重新读取", 8 /* PROPS */, ["onClick"])
          ]))
        : (!_ctx.ready)
          ? (_openBlock(), _createElementBlock("p", { key: 1 }, "正在读取配置…"))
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
                (_ctx.group===2)
                  ? (_openBlock(), _createElementBlock("article", { key: 0 }, [
                      _createElementVNode("b", null, "分库规则"),
                      _createElementVNode("small", null, "全局规则适用于所有选中的媒体库。可为单个库设置不同规则。"),
                      _createElementVNode("div", { class: "flex" }, [
                        _withDirectives(_createElementVNode("select", {
                          "aria-label": "指定规则媒体库",
                          "onUpdate:modelValue": $event => ((_ctx.lib) = $event)
                        }, [
                          _createElementVNode("option", { value: "" }, "选择媒体库"),
                          (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.byKey.target_ids.props.items, (o) => {
                            return (_openBlock(), _createElementBlock("option", {
                              key: o.value,
                              value: o.value
                            }, _toDisplayString(o.title) + _toDisplayString(_ctx.model.library_rules[o.value]?' · 已自定义':''), 9 /* TEXT, PROPS */, ["value"]))
                          }), 128 /* KEYED_FRAGMENT */))
                        ], 8 /* PROPS */, ["onUpdate:modelValue"]), [
                          [_vModelSelect, _ctx.lib]
                        ]),
                        (_ctx.lib)
                          ? (_openBlock(), _createElementBlock("button", {
                              key: 0,
                              onClick: _ctx.toggle
                            }, _toDisplayString(_ctx.model.library_rules[_ctx.lib]?'恢复全局规则':'自定义规则'), 9 /* TEXT, PROPS */, ["onClick"]))
                          : _createCommentVNode("v-if", true)
                      ]),
                      _createElementVNode("div", { class: "form" }, [
                        (_openBlock(), _createBlock(_resolveDynamicComponent(_ctx.PerLibrary), { key: _ctx.lib }))
                      ])
                    ]))
                  : _createCommentVNode("v-if", true)
              ], 512 /* NEED_PATCH */)
            ])),
      (_ctx.warning)
        ? (_openBlock(), _createElementBlock("p", {
            key: 3,
            class: "notice"
          }, _toDisplayString(_ctx.warning), 1 /* TEXT */))
        : _createCommentVNode("v-if", true)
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
      ref: "dialog",
      "aria-label": "确认立即执行"
    }, [
      _createElementVNode("section", null, "已选择保存后立即执行。将向媒体服务器提交符合规则的补缺请求。"),
      _createElementVNode("footer", null, [
        _createElementVNode("button", {
          onClick: $event => (_ctx.dialog.close())
        }, "取消", 8 /* PROPS */, ["onClick"]),
        _createElementVNode("button", {
          class: "primary push",
          onClick: _ctx.save
        }, "保存并执行", 8 /* PROPS */, ["onClick"])
      ])
    ], 512 /* NEED_PATCH */)
  ]))
}})(),
    setup(p,{emit}){
      emit('layout',{maxWidth:'68rem'})
      const model=reactive({}), panels=ref([]), group=ref(0), lib=ref(''), dialog=ref()
      const ready=ref(false),error=ref(''),warning=ref('')
      const sections=['服务器与媒体库','扫描计划','补全规则','队列与重试','通知与维护']
      const byKey={}
      function index(n){
        if(n.props?.model)byKey[n.props.model]=n
        n.content?.forEach(index)
      }
      async function load(){
        error.value=''
        try{
          const r=unwrap(await p.api.get('plugin/form/'+p.pluginId))
          const items=r?.conf?.[0]?.content
          if(items?.length!==5||!r.model||!Object.keys(p.initialConfig||{}).length)throw Error()
          Object.assign(model,JSON.parse(JSON.stringify({...r.model,...p.initialConfig})))
          model.library_rules ||= {}
          if(model.meta_refresh_mode==='full'){
            warning.value='旧版自动全量覆盖已改为安全补缺，覆盖操作请在缺项清单单独确认。'
            model.meta_refresh_mode='missing'
          }
          items.forEach(index)
          panels.value=items
          ready.value=true
        }catch{error.value='无法完整加载设置，请重新读取'}
      }
      onMounted(load)
      const search=useSettingsSearch(panels,group)
      function field(n,target=model,override=''){
        const type=n.component, attr={...n.props},key=override||attr.model
        if(key){
          attr['data-field']=key
          delete attr.model
          attr.modelValue=target[key]
          attr['onUpdate:modelValue']=v=>{target[key]=v}
          if(type==='VSwitch')delete attr.variant
        }
        search.bindPanel(n,attr)
        const children=()=>n.content?n.content.map(c=>field(c)):n.text
        return type.startsWith('V')?h(resolveComponent(type),attr,n.content||n.text?{default:children}:undefined):h(type,attr,children())
      }
      const Fields=()=>field(panels.value[group.value])
      const PerLibrary=()=>{
        const r=model.library_rules[lib.value]
        if(!r)return null
        return [field(byKey.meta_refresh_mode,r,'mode'),field(byKey.refresh_placeholder_episode_title,r,'titles'),
          field(byKey.missing_check_fields,r,'fields')]
      }
      function toggle(){
        if(model.library_rules[lib.value])delete model.library_rules[lib.value]
        else model.library_rules[lib.value]={mode:model.meta_refresh_mode,fields:[...model.missing_check_fields],titles:model.refresh_placeholder_episode_title}
      }
      function save(){
        if(!ready.value)return
        const invalid=Object.entries(byKey).find(([k,n])=>n.props.type==='number'&&
          (model[k]===''||!Number.isInteger(+model[k])||+model[k]<n.props.min||+model[k]>n.props.max))
        if(invalid){warning.value='请检查 '+invalid[1].props.label;return}
        if(!model.item_types?.length||!model.missing_check_fields?.length||
           Object.values(model.library_rules).some(r=>!r.fields?.length)){
          warning.value='条目类型与检查字段至少选择一项，请同时检查分库规则';return
        }
        if(model.meta_refresh_run_once&&!dialog.value.open){dialog.value.showModal();return}
        dialog.value.close()
        emit('save',JSON.parse(JSON.stringify(model)))
      }
      return {...search,ready,error,group,model,lib,sections,byKey,Fields,PerLibrary,toggle,dialog,warning,save,load}
    }
  }

  return {Page,Config}
}
