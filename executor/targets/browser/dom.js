// DOM and text readback for the AnyDive browser target (A-4.4).
// Evaluated as an expression: (<this file>)(opts) returns a JSON-able object.
// opts: {kind: "dom"|"text", region: {x,y,width,height}|null, role, name,
//        selector, text, max}. Coordinates are CSS pixels of the viewport,
// which equal display points and frame pixels (device scale 1).
// Password inputs are reported with the state "secure" and their value is
// never read.
(function (opts) {
  "use strict";
  // A form lets named controls shadow its properties and methods
  // (<input name="children">, <input name="getAttribute">), which could hide
  // its contents or break readback. S(el) reads a form through its
  // prototypes instead; raw(x) undoes S for identity checks.
  const RAW = Symbol("raw");
  const viaProto = (o, k) => {
    for (let p = Object.getPrototypeOf(o); p; p = Object.getPrototypeOf(p)) {
      const d = Object.getOwnPropertyDescriptor(p, k);
      if (!d) continue;
      if (d.get) return d.get.call(o);
      return typeof d.value === "function" ? d.value.bind(o) : d.value;
    }
    return undefined;
  };
  const S = el => el instanceof HTMLFormElement
    ? new Proxy(el, {get: (t, k) => k === RAW ? t : viaProto(t, k)})
    : el;
  const raw = x => (x && x[RAW]) || x;
  const VW = window.innerWidth, VH = window.innerHeight;
  const view = {x: 0, y: 0, width: VW, height: VH};
  const region = opts.region || null;
  const SKIP = new Set(["SCRIPT", "STYLE", "TEMPLATE", "NOSCRIPT", "HEAD", "META", "LINK", "TITLE"]);
  const ROLES = {
    BUTTON: "button", SELECT: "combobox", TEXTAREA: "textbox", H1: "heading", H2: "heading",
    H3: "heading", H4: "heading", H5: "heading", H6: "heading", NAV: "navigation", MAIN: "main",
    HEADER: "banner", FOOTER: "contentinfo", ASIDE: "complementary", FORM: "form", TABLE: "table",
    THEAD: "rowgroup", TBODY: "rowgroup", TFOOT: "rowgroup", TR: "row", TH: "columnheader",
    TD: "cell", UL: "list", OL: "list", LI: "listitem", IMG: "img", DIALOG: "dialog",
    P: "paragraph", OPTION: "option", FIELDSET: "group", LEGEND: "legend", DL: "list",
    DT: "term", DD: "definition", SUMMARY: "button", LABEL: "label", PROGRESS: "progressbar",
    METER: "meter", ARTICLE: "article", CAPTION: "caption", IFRAME: "iframe",
  };
  const INPUT_ROLES = {
    checkbox: "checkbox", radio: "radio", button: "button", submit: "button", reset: "button",
    image: "button", file: "button", range: "slider", number: "spinbutton", search: "searchbox",
  };
  const NAME_FROM_CONTENT = new Set(["button", "link", "heading", "option", "cell", "columnheader",
    "listitem", "legend", "label", "paragraph", "term", "definition", "caption", "status", "alert",
    "tab", "menuitem", "note", "row", "tooltip"]);
  const clean = (s, n) => {
    s = (s || "").replace(/\s+/g, " ").trim();
    return s.length > (n || 200) ? s.slice(0, n || 200) + "…" : s;
  };
  const isPassword = el => el.tagName === "INPUT" && (el.type || "").toLowerCase() === "password";
  const intersects = (a, b) => a.width > 0 && a.height > 0 &&
    a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
  const visible = el => {
    if (el.checkVisibility && !el.checkVisibility({visibilityProperty: true, opacityProperty: true})) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0;
  };
  const rectOf = el => {
    const r = el.getBoundingClientRect();
    return {x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height)};
  };
  const roleOf = el => {
    const explicit = (el.getAttribute("role") || "").trim().split(/\s+/)[0];
    if (explicit) return explicit;
    const tag = el.tagName;
    if (tag === "A") return el.hasAttribute("href") ? "link" : "";
    if (tag === "INPUT") {
      const t = (el.type || "text").toLowerCase();
      if (t === "hidden") return "";
      return INPUT_ROLES[t] || "textbox";
    }
    if (tag === "SELECT" && (el.multiple || el.size > 1)) return "listbox";
    if (tag === "SECTION") return el.hasAttribute("aria-label") || el.hasAttribute("aria-labelledby") ? "region" : "";
    if (el.isContentEditable && (!el.parentElement || !S(el.parentElement).isContentEditable)) return "textbox";
    return ROLES[tag] || "";
  };
  const textOfIds = ids => ids.split(/\s+/).map(id => {
    const n = document.getElementById(id);
    return n ? n.textContent : "";
  }).join(" ");
  const nameOf = (el, role) => {
    let n = el.getAttribute("aria-label");
    if (!n && el.hasAttribute("aria-labelledby")) n = textOfIds(el.getAttribute("aria-labelledby"));
    if (!n && el.labels && el.labels.length) n = Array.from(el.labels).map(l => l.textContent).join(" ");
    if (!n && el.tagName === "INPUT" && ["submit", "button", "reset"].includes((el.type || "").toLowerCase())) n = el.value;
    if (!n && el.tagName === "IMG") n = el.getAttribute("alt");
    if (!n && el.tagName === "FIELDSET") { const lg = el.querySelector("legend"); if (lg) n = lg.textContent; }
    if (!n && NAME_FROM_CONTENT.has(role)) n = el.innerText || el.textContent;
    if (!n) n = el.getAttribute("placeholder") || el.getAttribute("title");
    return clean(n);
  };
  const valueOf = el => {
    if (isPassword(el)) return null;
    const tag = el.tagName;
    if (tag === "INPUT") {
      const t = (el.type || "text").toLowerCase();
      if (["checkbox", "radio", "button", "submit", "reset", "image", "file"].includes(t)) return null;
      return clean(el.value, 2000);
    }
    if (tag === "TEXTAREA") return clean(el.value, 2000);
    if (tag === "SELECT") return clean(Array.from(el.selectedOptions).map(o => o.text).join(", "));
    if (el.isContentEditable) return clean(el.innerText, 2000);
    if (el.getAttribute("aria-valuenow") !== null) return el.getAttribute("aria-valuenow");
    return null;
  };
  const statesOf = (el, rect) => {
    const s = [];
    if (document.activeElement === raw(el)) s.push("focused");
    if (el.disabled || el.getAttribute("aria-disabled") === "true") s.push("disabled");
    if (el.checked || el.getAttribute("aria-checked") === "true") s.push("checked");
    if (el.selected || el.getAttribute("aria-selected") === "true") s.push("selected");
    if (el.required || el.getAttribute("aria-required") === "true") s.push("required");
    if (el.readOnly || el.getAttribute("aria-readonly") === "true") s.push("readonly");
    if (el.getAttribute("aria-expanded") === "true") s.push("expanded");
    if (el.getAttribute("aria-busy") === "true") s.push("busy");
    if (el.getAttribute("aria-invalid") === "true") s.push("invalid");
    if (isPassword(el)) s.push("secure");
    if (!intersects(rect, view)) s.push("offscreen");
    return s;
  };
  const refOf = el => {
    if (el.id && document.querySelectorAll("#" + CSS.escape(el.id)).length === 1) return "#" + CSS.escape(el.id);
    const parts = [];
    for (let e = el; e && e.nodeType === 1 && raw(e) !== document.documentElement; e = e.parentElement && S(e.parentElement)) {
      if (e.id && document.querySelectorAll("#" + CSS.escape(e.id)).length === 1) { parts.unshift("#" + CSS.escape(e.id)); break; }
      let i = 1;
      for (let p = e.previousElementSibling && S(e.previousElementSibling); p; p = p.previousElementSibling && S(p.previousElementSibling)) if (p.tagName === e.tagName) i++;
      parts.unshift(e.tagName.toLowerCase() + ":nth-of-type(" + i + ")");
    }
    return parts.join(" > ");
  };
  const ownText = el => {
    let s = "";
    for (const c of el.childNodes) if (c.nodeType === 3) s += c.textContent;
    return clean(s);
  };
  const lc = s => (s || "").toLowerCase();

  // Where a form control's form submits (RFC 0008). Resolved by the browser
  // (form owner, base URL, defaults), never from labels. This script runs in
  // an isolated world, so the page cannot patch these getters.
  const absURL = u => {
    try {
      const x = new URL(u, document.baseURI);
      x.username = ""; x.password = "";
      return x.href.length > 2000 ? x.href.slice(0, 2000) + "…" : x.href;
    } catch (e) { return ""; }
  };
  // Forms let named controls shadow their own properties (<input
  // name="action">), so read attributes through Element.prototype.
  const attr = (el, a) => Element.prototype.getAttribute.call(raw(el), a);
  const hasAttr = (el, a) => Element.prototype.hasAttribute.call(raw(el), a);
  const METHODS = new Set(["get", "post", "dialog"]);
  const method = v => METHODS.has(lc(v)) ? lc(v) : "get";
  const SUBMITTERS = new Set(["submit", "image"]);
  const ownerForm = el => {
    el = raw(el);
    if (el instanceof HTMLFormElement) return el;
    const f = viaProto(el, "form");
    return f instanceof HTMLFormElement ? f : null;
  };
  const formTarget = el => {
    const out = {};
    const form = ownerForm(el);
    if (!form) return out;
    out.form_action = absURL(attr(form, "action") || document.URL);
    out.form_method = method(attr(form, "method"));
    const t = lc(attr(el, "type"));
    const submitter = (el.tagName === "BUTTON" && (t === "" || t === "submit")) ||
      (el.tagName === "INPUT" && SUBMITTERS.has(t));
    if (submitter) {
      if (hasAttr(el, "formaction")) out.formaction = absURL(attr(el, "formaction") || document.URL);
      if (hasAttr(el, "formmethod")) out.formmethod = method(attr(el, "formmethod"));
    }
    return out;
  };

  let count = 0, truncated = false;
  const matches = (node, el) => {
    if (opts.role && lc(node.role) !== lc(opts.role)) return false;
    if (opts.name && !lc(node.name).includes(lc(opts.name))) return false;
    if (opts.selector && !el.matches(opts.selector)) return false;
    return true;
  };
  const filtering = !!(opts.role || opts.name || opts.selector);
  if (opts.selector) document.querySelector(opts.selector); // throws on a bad selector

  // build returns the nodes for el: itself with its children, or its
  // children promoted when el is not worth a node of its own.
  function build(el, inMatch) {
    el = S(el);
    if (truncated || SKIP.has(el.tagName) || !visible(el)) return [];
    const rect = rectOf(el);
    const role = roleOf(el);
    let node = null;
    if (role && role !== "presentation" && role !== "none" && role !== "generic") {
      node = {role: role};
      const name = nameOf(el, role);
      if (name) node.name = name;
    } else {
      const t = ownText(el);
      if (t) node = {role: "text", name: t};
    }
    if (node && region && !intersects(rect, region)) node = null;
    const want = node && (inMatch || !filtering || matches(node, el));
    if (want) {
      if (count >= opts.max) { truncated = true; return []; }
      count++;
      const v = valueOf(el);
      if (v !== null && v !== "") node.value = v;
      node.bounds = rect;
      const st = statesOf(el, rect);
      if (st.length) node.states = st;
      node.ref = refOf(el);
      const at = {tag: el.tagName.toLowerCase()};
      for (const a of ["id", "name", "type", "href"]) {
        const v = el.getAttribute(a);
        if (v) at[a] = clean(v, 300);
      }
      Object.assign(at, formTarget(el));
      node.attributes = at;
    }
    const kids = [];
    const childEls = Array.from(el.children);
    if (el.shadowRoot) childEls.push(...el.shadowRoot.children);
    for (const c of childEls) kids.push(...build(c, inMatch || !!want));
    if (want) {
      if (kids.length) node.children = kids;
      return [node];
    }
    return kids;
  }

  if (opts.kind === "text") {
    const area = region || view;
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
    const out = [];
    let lastBottom = null;
    const range = document.createRange();
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const p = n.parentElement && S(n.parentElement);
      if (!p || SKIP.has(p.tagName) || !visible(p)) continue;
      const s = clean(n.textContent, 100000);
      if (!s) continue;
      range.selectNodeContents(n);
      const rects = Array.from(range.getClientRects()).filter(r => intersects(r, area));
      if (!rects.length) continue;
      const top = rects[0].top;
      out.push(lastBottom !== null && top < lastBottom - 2 ? " " : (out.length ? "\n" : ""));
      out.push(s);
      lastBottom = rects[rects.length - 1].bottom;
    }
    let text = out.join("");
    if (opts.text) text = text.split("\n").filter(l => lc(l).includes(lc(opts.text))).join("\n");
    return {text: text};
  }
  const root = document.body || document.documentElement;
  const nodes = root ? build(root, false) : [];
  return {nodes: nodes, truncated: truncated};
})
