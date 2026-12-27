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
  const Style = () => h('style', null, ".csl {\n  --ink:rgb(var(--v-theme-on-surface,30,45,64));\n  --muted:rgba(var(--v-theme-on-surface,30,45,64),.67);\n  --paper:rgb(var(--v-theme-surface,255,255,255));\n  --line:rgba(var(--v-theme-on-surface,30,45,64),.13);\n  --wash:rgba(var(--v-theme-on-surface,30,45,64),.034);\n  --brand:rgb(var(--v-theme-primary,65,93,203));\n  --tint:rgba(var(--v-theme-primary,65,93,203),.095);\n  position:relative; background:var(--paper); color:var(--ink); font-size:14px; line-height:1.5;\n  display:flex;flex-direction:column;width:100%;max-height:90dvh;overflow:hidden;\n  container:csl / inline-size; border-radius:14px; text-align:start;\n}\n.csl :is(header,footer,.csl-flex,nav) {display:flex;gap:9px;align-items:center;flex-wrap:wrap}\n.csl :is(header,footer){padding:14px 22px;flex:none}\n.csl header{border-bottom:1px solid var(--line);gap:13px;font-size:18px}\n.csl footer{border-top:1px solid var(--line);justify-content:flex-end;padding-block:10px}\n.csl main,.csl dialog>section{padding:18px 22px;overflow:auto;min-height:0;overscroll-behavior:contain}\n.csl :is(b,strong){font-weight:620}\n.csl small{color:var(--muted);display:block;font-size:12px;font-weight:400;line-height:1.65}\n.csl .csl-icon{width:17px;height:17px;flex:none}\n.csl .csl-logo,.csl .csl-avatar{display:grid;place-items:center;background:var(--tint);color:var(--brand);width:40px;height:40px;border-radius:12px;flex:none;font-weight:650}\n.csl .csl-logo svg{width:24px;height:24px}\n.csl :is(button,select):not(.csl-form *){background:var(--wash);color:inherit;display:inline-flex;align-items:center;justify-content:center;gap:6px;padding:7px 11px;font-size:13px;line-height:1.5;border-radius:8px;border:1px solid var(--line);cursor:pointer;transition:background .15s}\n.csl button:not(.csl-form *):is(:hover,.active){background:var(--tint);color:var(--brand);border-color:var(--brand)}\n.csl button:disabled{opacity:.55;cursor:wait}\n.csl button.csl-primary:not(.csl-form *){background:var(--brand);color:rgb(var(--v-theme-on-primary,255,255,255))}\n.csl button.csl-primary:hover{filter:brightness(1.12)}\n.csl button.csl-close:not(.csl-form *){border:0;background:none;margin-inline-start:auto;width:42px;height:42px;padding:6px}\n.csl button.csl-close:hover{background:var(--wash)}\n.csl .csl-close svg{width:28px;height:28px}\n.csl .csl-push{margin-inline-start:auto}\n.csl .csl-controls{margin-inline-start:12px}\n.csl .csl-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}\n.csl .ok{--tone:rgb(var(--v-theme-success,28,164,118));color:var(--tone)}\n.csl .auto{--tone:rgb(var(--v-theme-warning,206,141,29));color:var(--tone)}\n.csl .issue{--tone:rgb(var(--v-theme-error,214,81,84));color:var(--tone)}\n.csl .csl-metrics button:not(.csl-form *){display:grid;text-align:start;justify-content:start;gap:2px;padding:12px 16px;border-radius:12px}\n.csl .csl-metrics strong{font-size:25px;color:var(--tone,var(--brand));font-variant-numeric:tabular-nums}\n.csl nav{margin:14px 0 9px;border-bottom:1px solid var(--line);gap:16px}\n.csl nav button:not(.csl-form *){background:none;border:0;border-bottom:2px solid transparent;border-radius:0;padding:11px 6px;font-size:14px}\n.csl nav button.active:not(.csl-form *){border-color:var(--brand);background:none;font-weight:600}\n.csl .csl-row{display:grid;grid-template-columns:1.15fr 1.12fr 1fr 1.42fr;gap:12px;align-items:center;padding:17px 6px;border-bottom:1px solid var(--line);overflow-wrap:anywhere;font-size:13px}\n.csl .csl-row:last-child{border-bottom:0}\n.csl .csl-row>div:first-child{flex-wrap:nowrap}\n.csl .csl-row>div:last-child{gap:5px}\n.csl .csl-label{color:var(--muted);padding-block:7px;font-size:12px}\n.csl .csl-avatar{height:34px;width:34px;border-radius:10px}\n.csl .csl-avatar.dian115{background:#aa66dd20;color:color-mix(in srgb,#af6cd8 80%,var(--ink))}\n.csl .csl-avatar.sehuatang{background:#f38d4320;color:color-mix(in srgb,#e7803c 80%,var(--ink))}\n.csl .csl-badge{display:inline-block;border-radius:7px;padding:4px 8px;background:color-mix(in srgb,currentColor 10%,transparent);font-weight:550}\n.csl .csl-row small{margin-top:4px}\n.csl .csl-empty{text-align:center;padding:36px 0}\n.csl dialog{margin:auto;width:min(630px,95vw);max-height:85dvh;border:1px solid var(--line);background:var(--paper);color:var(--ink);border-radius:15px;padding:0}\n.csl dialog[open]{display:flex;flex-direction:column}\n.csl dialog::backdrop{background:rgba(10,14,27,.55)}\n.csl dialog header b{max-width:75%;overflow-wrap:anywhere}\n.csl article{padding:12px;background:var(--wash);border:1px solid var(--line);border-radius:10px;margin:10px 0}\n.csl .csl-cloud .csl-flex{margin-top:10px}\n.csl .csl-days{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:5px;margin:10px 0}\n.csl .csl-days button:not(.csl-form *){color:var(--tone,var(--muted));padding:7px 0;font-size:12px}\n.csl .csl-days .active{outline:1px solid var(--brand)}\n.csl select:not(.csl-form *){appearance:auto;background:var(--paper)}\n.csl .csl-config{display:grid;grid-template-columns:165px minmax(0,1fr);gap:15px;min-height:min(50vh,430px)}\n.csl .csl-config aside{display:grid;align-content:start;gap:6px}\n.csl .csl-config aside button:not(.csl-form *){justify-content:start;padding:11px}\n.csl .csl-plan:not(.csl-form *){display:flex;width:100%;margin-top:6px;justify-content:space-between}\n.csl .csl-form :is(.v-expansion-panel,.v-expansion-panel-title,.v-col,.v-input){min-width:0;max-width:100%}\n.csl .csl-form .v-expansion-panel-title{padding-inline:12px;flex-wrap:wrap}\n.csl .csl-form .v-chip{max-width:100%;height:auto;min-height:28px}\n.csl .csl-form .v-chip__content{white-space:normal;overflow-wrap:anywhere}\n@container csl (max-width:940px){\n .csl .csl-row{grid-template-columns:1fr 1fr}\n .csl .csl-row>div:nth-child(2){text-align:end}\n .csl .csl-label{display:none}\n .csl .csl-row>div:last-child{justify-content:end}\n}\n@container csl (max-width:680px){\n .csl .csl-metrics{grid-template-columns:1fr 1fr;gap:7px}\n .csl .csl-metrics button:not(.csl-form *){padding:8px 12px}\n .csl .csl-metrics strong{font-size:21px}\n .csl .csl-config{display:block}\n .csl .csl-config aside{grid-template-columns:repeat(3,1fr);margin-bottom:12px}\n .csl .csl-config aside button:not(.csl-form *){padding:8px 2px;justify-content:center;font-size:12px}\n .csl :is(header,footer,main,dialog>section){padding:11px 12px}\n .csl header{gap:7px;font-size:16px}\n .csl .csl-controls{order:4;width:100%;margin:0}\n .csl nav{gap:2px;justify-content:space-between}\n .csl nav button:not(.csl-form *){padding:8px 3px;font-size:13px}\n .csl .csl-row{gap:10px 4px;padding:13px 0}\n .csl .csl-row>div:last-child{grid-column:1/-1;justify-content:start}\n .csl .csl-row button:not(.csl-form *){padding:7px;font-size:12px}\n .csl .csl-avatar{width:28px;height:30px}\n .csl small{font-size:11px}\n .csl .csl-form .v-expansion-panel-text__wrapper{padding-inline:12px}\n}\n")
  // Inline strokes also work when MoviePilot has no MDI webfont installed.
  const paths = {
    close:'M5 5l14 14M19 5L5 19',
    refresh:'M20 5v6h-6M20 11a8 8 0 1 0-2 7',
    tune:'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4v4M17 10v4M6 16v4',
    calendar:'M3 5h18v16H3zM7 3v4M17 3v4M3 10h18M8 15l3 3 5-5',
  }
  const Glyph = ({name})=>h('svg',{class:'csl-icon',viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    'stroke-width':name==='close'?2.2:1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'},[h('path',{d:paths[name]})])
  const props = ['api','pluginId','initialConfig','show_switch']
  const emits = ['layout','close','save','switch']
  const unwrap = x => x && typeof x.success === 'boolean' && 'data' in x && x.success ? x.data : x
  const root = 'plugin/CustomSiteLogin/'
  const sections=['基础与计划','98 堂','Chiphell','颠影','通知与每日查漏','凭据与存储']
  const siteIndex={sehuatang:1,chiphell:2,dian115:3}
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
                      class: "csl-flex",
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
    props,emits,components:{Style,Glyph,Snapshot},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, createElementVNode: _createElementVNode, toDisplayString: _toDisplayString, createTextVNode: _createTextVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, createCommentVNode: _createCommentVNode, renderList: _renderList, Fragment: _Fragment, normalizeClass: _normalizeClass, vModelSelect: _vModelSelect, withDirectives: _withDirectives, withModifiers: _withModifiers } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")
  const _component_Snapshot = _resolveComponent("Snapshot")

  return (_openBlock(), _createElementBlock("div", { class: "csl" }, [
    _createVNode(_component_Style),
    _createElementVNode("header", null, [
      _createElementVNode("div", { class: "csl-logo" }, [
        _createVNode(_component_Glyph, { name: "calendar" })
      ]),
      _createElementVNode("div", null, [
        _createElementVNode("b", null, "站点自动签到"),
        _createElementVNode("small", null, _toDisplayString(_ctx.data?.now || '正在读取') + " · 北京时间", 1 /* TEXT */)
      ]),
      _createElementVNode("div", { class: "csl-flex csl-controls" }, [
        (_ctx.show_switch!==false)
          ? (_openBlock(), _createElementBlock("button", {
              key: 0,
              onClick: $event => (_ctx.settings())
            }, [
              _createVNode(_component_Glyph, { name: "tune" }),
              _createTextVNode("设置")
            ], 8 /* PROPS */, ["onClick"]))
          : _createCommentVNode("v-if", true),
        _createElementVNode("button", {
          disabled: _ctx.busy,
          onClick: _ctx.refresh
        }, [
          _createVNode(_component_Glyph, { name: "refresh" }),
          _createTextVNode("刷新")
        ], 8 /* PROPS */, ["disabled", "onClick"])
      ]),
      _createElementVNode("button", {
        class: "csl-close",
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
            class: "issue"
          }, _toDisplayString(_ctx.error), 1 /* TEXT */))
        : _createCommentVNode("v-if", true),
      (_ctx.data)
        ? (_openBlock(), _createElementBlock(_Fragment, { key: 1 }, [
            (!_ctx.data.enabled)
              ? (_openBlock(), _createElementBlock("p", { key: 0 }, "自动签到已关闭，前往设置开启。"))
              : _createCommentVNode("v-if", true),
            _createElementVNode("div", { class: "csl-metrics" }, [
              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.cards, ([id,label,n]) => {
                return (_openBlock(), _createElementBlock("button", {
                  key: id,
                  class: _normalizeClass([id,{active:_ctx.status===id}]),
                  onClick: $event => (_ctx.status=_ctx.status===id?'':id)
                }, [
                  _createElementVNode("span", null, _toDisplayString(label), 1 /* TEXT */),
                  _createElementVNode("strong", null, _toDisplayString(n), 1 /* TEXT */)
                ], 10 /* CLASS, PROPS */, ["onClick"]))
              }), 128 /* KEYED_FRAGMENT */))
            ]),
            _createElementVNode("nav", null, [
              (_openBlock(true), _createElementBlock(_Fragment, null, _renderList({'':'全部账号',..._ctx.data.sites}, (name, k) => {
                return (_openBlock(), _createElementBlock("button", {
                  key: k,
                  class: _normalizeClass({active:_ctx.site===k}),
                  onClick: $event => {_ctx.site=k;_ctx.status=''}
                }, _toDisplayString(name), 11 /* TEXT, CLASS, PROPS */, ["onClick"]))
              }), 128 /* KEYED_FRAGMENT */))
            ]),
            (_ctx.rows.length)
              ? (_openBlock(), _createElementBlock("div", {
                  key: 1,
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
                _createElementVNode("div", { class: "csl-flex" }, [
                  _createElementVNode("span", {
                    class: _normalizeClass(["csl-avatar", r.site])
                  }, _toDisplayString({sehuatang:'98',chiphell:'CH',dian115:'颠'}[r.site]), 3 /* TEXT, CLASS */),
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
                _createElementVNode("div", { class: "csl-flex" }, [
                  _createElementVNode("button", {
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
                        class: "csl-primary"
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
                  key: 2,
                  class: "csl-empty"
                }, _toDisplayString(_ctx.site&&!_ctx.data.selected.includes(_ctx.site)?'该站点未启用':_ctx.status?'没有符合条件的账号':'暂无可用账号，请在设置中添加或启用'), 1 /* TEXT */))
              : _createCommentVNode("v-if", true)
          ], 64 /* STABLE_FRAGMENT */))
        : _createCommentVNode("v-if", true)
    ]),
    (_ctx.data)
      ? (_openBlock(), _createElementBlock("footer", { key: 0 }, [
          _createElementVNode("small", null, "22:30 · 查漏" + _toDisplayString(_ctx.data.enabled&&_ctx.data.evening?'开启':'关闭') + " · 汇总" + _toDisplayString(_ctx.data.enabled&&_ctx.data.summary?'开启':'关闭') + _toDisplayString(_ctx.data.reviewed?' · 今日已执行':''), 1 /* TEXT */),
          _createElementVNode("button", {
            class: "csl-push",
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
          class: "csl-close",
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
                  class: "csl-primary",
                  disabled: _ctx.posting||!_ctx.selected.can_run,
                  onClick: $event => (_ctx.act(_ctx.selected,'run'))
                }, "确认补签", 8 /* PROPS */, ["disabled", "onClick"])
              ])
            ], 64 /* STABLE_FRAGMENT */))
          : (_ctx.selected&&_ctx.modal==='detail')
            ? (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
                _createElementVNode("section", null, [
                  _createElementVNode("div", { class: "csl-flex" }, [
                    _createElementVNode("b", {
                      class: _normalizeClass(_ctx.selected.group)
                    }, _toDisplayString(_ctx.selected.result), 3 /* TEXT, CLASS */),
                    _createTextVNode(_toDisplayString(_ctx.selected.step), 1 /* TEXT */)
                  ]),
                  _createElementVNode("small", null, "最近成功 " + _toDisplayString(_ctx.selected.stats.last||'—') + " · " + _toDisplayString(_ctx.selected.source||'暂无核验来源'), 1 /* TEXT */),
                  _createElementVNode("article", { class: "csl-flex" }, [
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
                  _createElementVNode("div", { class: "csl-flex" }, [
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
                        class: "csl-flex"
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
                            class: "csl-primary",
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
      emit('layout',{maxWidth:'70rem'})
      const data=ref(), error=ref(''), busy=ref(false), posting=ref(false)
      const status=ref(''), site=ref(''), key=ref(''), modal=ref(''), dialog=ref()
      const date=ref(''), range=ref(30), view=ref('logs'), filter=ref('all'), page=ref(1)
      const all=computed(()=>data.value?.rows||[])
      const selected=computed(()=>all.value.find(x=>x.key===key.value))
      const siteRows=computed(()=>all.value.filter(x=>!site.value||x.site===site.value))
      const rows=computed(()=>siteRows.value.filter(x=>!status.value||x.group===status.value))
      const cards=computed(()=>{
        const count=k=>siteRows.value.filter(x=>x.group===k).length
        const n=siteRows.value.length
        return [['','今日进度',count('ok')+' / '+n],['ok','已完成',count('ok')],
                ['auto','自动处理中',count('auto')],['issue','需要处理',count('issue')]]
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
      return {data,error,busy,posting,status,site,rows,all,cards,selected,modal,dialog,records,date,
        range,view,filter,page,pages,refresh,settings,show,hide,choose,act,siteIndex}
    }
  }
    const Config={
    props,emits,components:{Style,Glyph,Snapshot},render:(function(){const { resolveComponent: _resolveComponent, createVNode: _createVNode, createElementVNode: _createElementVNode, toDisplayString: _toDisplayString, createTextVNode: _createTextVNode, openBlock: _openBlock, createElementBlock: _createElementBlock, createCommentVNode: _createCommentVNode, renderList: _renderList, Fragment: _Fragment, normalizeClass: _normalizeClass, resolveDynamicComponent: _resolveDynamicComponent, createBlock: _createBlock } = Vue

return function render(_ctx, _cache) {
  const _component_Style = _resolveComponent("Style")
  const _component_Glyph = _resolveComponent("Glyph")
  const _component_Snapshot = _resolveComponent("Snapshot")

  return (_openBlock(), _createElementBlock("div", { class: "csl" }, [
    _createVNode(_component_Style),
    _createElementVNode("header", null, [
      _createElementVNode("div", { class: "csl-logo" }, [
        _createVNode(_component_Glyph, { name: "tune" })
      ]),
      _createElementVNode("div", null, [
        _createElementVNode("b", null, "站点自动签到"),
        _createElementVNode("small", null, "插件设置 · " + _toDisplayString(_ctx.model.enabled?'已开启':'已关闭'), 1 /* TEXT */)
      ]),
      _createElementVNode("button", {
        class: "csl-close",
        "aria-label": "关闭设置",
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
          : (_openBlock(), _createElementBlock("div", {
              key: 2,
              class: "csl-config"
            }, [
              _createElementVNode("aside", null, [
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(_ctx.sections, (g, i) => {
                  return (_openBlock(), _createElementBlock("button", {
                    key: g,
                    class: _normalizeClass({active:_ctx.group===i}),
                    onClick: $event => (_ctx.group=i)
                  }, _toDisplayString(g), 11 /* TEXT, CLASS, PROPS */, ["onClick"]))
                }), 128 /* KEYED_FRAGMENT */))
              ]),
              _createElementVNode("div", null, [
                _createElementVNode("div", { class: "csl-form" }, [
                  (_openBlock(), _createBlock(_resolveDynamicComponent(_ctx.Fields), { key: _ctx.group }))
                ]),
                (_ctx.group===0)
                  ? (_openBlock(), _createElementBlock("div", { key: 0 }, [
                      _createElementVNode("small", null, "执行计划 · 北京时间"),
                      (_openBlock(), _createElementBlock(_Fragment, null, _renderList(['sehuatang','chiphell','dian115'], (k, i) => {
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
                (_ctx.group===5)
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
              ])
            ]))
    ]),
    _createElementVNode("footer", null, [
      (_ctx.show_switch!==false)
        ? (_openBlock(), _createElementBlock("button", {
            key: 0,
            onClick: $event => (_ctx.$emit('switch'))
          }, "查看数据", 8 /* PROPS */, ["onClick"]))
        : _createCommentVNode("v-if", true),
      _createElementVNode("small", { class: "csl-push" }, "保存后生效"),
      _createElementVNode("button", {
        class: "csl-primary",
        disabled: !_ctx.ready,
        onClick: _ctx.save
      }, "保存设置", 8 /* PROPS */, ["disabled", "onClick"])
    ]),
    _createElementVNode("dialog", {
      ref: "confirm",
      "aria-label": "确认设置"
    }, [
      _createElementVNode("header", null, [
        _createTextVNode("确认保存"),
        _createElementVNode("button", {
          class: "csl-close",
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
          class: "csl-primary",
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
          if(items?.length!==6||!result?.model||!Object.keys(p.initialConfig||{}).length)throw Error()
          Object.assign(model,JSON.parse(JSON.stringify({...result.model,...p.initialConfig})))
          panels.value=items
          ready.value=true
        }catch{error.value=true}
      }
      onMounted(load)
      function field(node){
        const attr={...node.props}, type=node.component, k=attr.model
        if(k){
          delete attr.model
          attr.modelValue=model[k]
          attr['onUpdate:modelValue']=v=>{model[k]=v}
          if(k.endsWith('_cookie'))attr.type='password'
        }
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
      return {model,sections,group,Fields,error,ready,load,confirm,save,showCloud}
    }
  }

  return {Page,Config}
}
