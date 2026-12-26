"use strict";
// What an app is given: `data`, and `show`, `sum`, `label` and `bars` for the figures in it. It runs
// before the app's code.
const page = (() => {
  // The policy of the page stops every request, but in some browsers no calls. No frame inside can give these back.
  delete globalThis.RTCPeerConnection;
  delete globalThis.webkitRTCPeerConnection;

  const {display, lists, figures} = JSON.parse(document.getElementById("data").textContent);
  const about = new Map(Object.entries(figures));
  for (const [name, list] of Object.entries(lists)) {
    for (const column of list.columns) about.set(`${name}.${column.key}`, column);
  }

  // The units of a figure that the page works out itself. A column or figure of that name comes first.
  const UNITS = ["percent", "points", "days", "number"];
  const named = (path) => about.has(path) ? [path] : [...about.keys()].filter((name) => name.endsWith(`.${path}`));

  function known(path) {
    const found = named(path);
    if (found.length === 1) return about.get(found[0]);
    throw new Error(`there is no "${path}": there are ${[...about.keys()].map((k) => `"${k}"`).join(", ")}. `
      + "A figure you worked out takes the name of one with its unit; a count takes none");
  }

  // A name that is not there is a mistake of the page, never a blank for its reader.
  function strict(object, what) {
    return new Proxy(object, {get(target, key) {
      if (typeof key === "string" && !(key in target) && key !== "toJSON" && key !== "then") {
        throw new Error(`there is no "${key}" in ${what}: there are ${Object.keys(target).join(", ")}`);
      }
      return target[key];
    }});
  }

  const data = {};
  for (const [name, figure] of Object.entries(figures)) data[name] = figure.value;
  for (const [name, list] of Object.entries(lists)) {
    const rows = list.rows.map((row) => strict(Object.freeze(Object.fromEntries(
      list.columns.map((column, n) => [column.key, row[n]]))), `a row of ${name}`));
    // The list is its rows. Models also write `data.loans.rows`, after the reference it came from.
    data[name] = Object.freeze(Object.defineProperty(rows, "rows", {value: rows}));
  }

  // The same as `keystone.core.display.figure` writes in the answer.
  function rounded(value, decimals) {
    const scaled = value * 10 ** decimals;
    const tie = Number.isInteger(value * 2 ** (decimals + 1)) && scaled % 1 === 0.5;
    return (tie && Math.floor(scaled) % 2 === 0 ? Math.floor(scaled) / 10 ** decimals : value).toFixed(decimals);
  }

  function number(value, decimals, fixed = false) {
    let [whole, part = ""] = rounded(Math.abs(value), decimals).split(".");
    if (!fixed || !/[1-9]/.test(part)) part = part.replace(/0+$/, "");
    const groups = display.grouping === "indian" ? /\B(?=(\d\d)*\d{3}$)/g : /\B(?=(\d{3})+$)/g;
    const shown = whole.replace(groups, display.thousands_sep) + (part && display.decimal_sep + part);
    return (value < 0 && /[1-9]/.test(shown) ? "-" : "") + shown;
  }

  function atLeast(value, decimals, fixed) {
    const least = 10 ** -decimals;
    if (value === 0 || Math.abs(value) >= least) return number(value, decimals, fixed);
    return (value > 0 ? "<" : ">-") + number(least, decimals);
  }

  function money(value, mark) {
    const from = (scale) => Math.abs(value) >= Math.max(scale.scale, display.auto_scale_from);
    const scale = display.money_scale === "auto" ? display.money_scales.find(from)
      : display.money_scales.find((s) => s.name === display.money_scale);
    const of = scale ? value / scale.scale : value, decimals = display.decimals.money ?? 2;
    if (of !== 0 && Math.abs(of) < 10 ** -decimals) return mark + atLeast(of, decimals);
    return (of < 0 ? "-" : "") + mark + number(Math.abs(of), decimals, !scale) + (scale?.suffix ?? "");
  }

  function show(value, path) {
    const column = path === undefined ? {unit: "count"} : UNITS.includes(path) && !named(path).length ? {unit: path}
      : known(path);
    if (value === undefined) throw new Error(`show() was given nothing to show${path ? ` for "${path}"` : ""}`);
    if (value === null || Number.isNaN(value)) return display.null;
    if (column.texts && Object.hasOwn(column.texts, value)) return column.texts[value];
    if (typeof value !== "number") return String(value);
    if (!Number.isFinite(value)) return display.null;
    const {unit, detail} = column;
    if (unit === "money") return money(value, detail);
    const text = atLeast(value, display.decimals[unit] ?? display.decimals.number ?? 2);
    if (display.said[unit]) return display.said[unit][Math.abs(value) === 1 ? 0 : 1].replace("{}", () => text);
    return {percent: `${text}%`, quantity: detail ? `${text} ${detail}` : text}[unit] ?? text;
  }

  function sum(rows, path) {
    const column = known(path);
    if (!column.adds) throw new Error(`"${path}" can't be added up: ${column.label} is no amount or count`);
    return rows.reduce((total, row) => total + (row[column.key] ?? 0), 0);
  }

  const label = (path) => known(path).label;

  // Drawn here, so that the length of a bar is always right.
  function bars(rows, name, path) {
    const [names, values] = [known(name), known(path)];
    if (!names.key || !values.key) throw new Error("bars() takes two columns of a list, for the names and the figures");
    // A row that was worked out may call its figure anything ({branch, value}): `path` says what it is.
    const figureOf = (row) => {
      if (values.key in row) return row[values.key];
      const others = Object.keys(row).filter((key) => key !== names.key);
      if (others.length === 1) return row[others[0]];
      throw new Error(`bars() was given a row without "${values.key}": it has ${Object.keys(row).join(", ")}`);
    };
    const size = (row) => Math.abs(figureOf(row) ?? 0), most = Math.max(...rows.map(size));
    const given = new Set(Object.values(lists).flatMap((list) => list.columns.flatMap((column, n) =>
      column === names ? list.rows.map((row) => row[n]) : [])));
    const chart = document.createElement("div");
    chart.className = "bars";
    for (const row of rows) {
      const [of, bar, figure] = ["span", "i", "span"].map((kind) => chart.appendChild(document.createElement(kind)));
      of.textContent = show(row[names.key], name);
      if (!of.textContent.trim() && !given.has(row[names.key])) {
        throw new Error(`bars() was given a row without a name: its "${names.key}" is empty`);
      }
      bar.style.width = `${most && 100 * size(row) / most}%`;
      bar.className = figureOf(row) < 0 ? "below" : "";
      figure.textContent = show(figureOf(row), path);
    }
    return chart;
  }

  function failed(why) {
    const note = document.createElement("p");
    note.className = "failed";
    note.textContent = display.stopped.replace("{}", () => why);
    document.body?.prepend(note);
  }

  function figuresIn(node) {
    const texts = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) {
      texts.currentNode.data = texts.currentNode.data.replace(/\{(\w+)\}/g, (all, name) =>
        Object.hasOwn(figures, name) ? show(data[name], name) : all);
    }
  }

  addEventListener("error", ({message}) => failed(message));
  addEventListener("unhandledrejection", ({reason}) => failed(reason));
  return (app) => addEventListener("DOMContentLoaded", () => {
    figuresIn(document.body);
    app(strict(data, "data"), show, sum, label, bars);
  });
})();
