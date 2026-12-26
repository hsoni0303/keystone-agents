"use strict";
// The outer page. It holds the app's code and data and shows them in a frame of its own; the app can't reach it.
const held = JSON.parse(document.getElementById("held").textContent);

function show(data, sources) {
  const frame = document.createElement("iframe");
  frame.sandbox = "allow-scripts";
  frame.title = document.title;
  frame.srcdoc = held.before + JSON.stringify(data).replaceAll("<", "\\u003c") + held.after;
  document.querySelector("iframe").replaceWith(frame);
  document.getElementById("sources").replaceChildren(...sources.map((line) => {
    const item = document.createElement("li");
    item.textContent = line;
    return item;
  }));
}

// A page that shows this one has its title beside it already.
document.documentElement.classList.toggle("framed", parent !== self);
document.querySelector("h1").hidden = parent !== self;
show(held.data, held.sources);
// Newer data comes from the page that shows this one, and from nobody else: not from the app either.
addEventListener("message", ({source, data}) => {
  if (parent !== self && source === parent && data?.keystone === "data" && data.data && Array.isArray(data.sources)) {
    show(data.data, data.sources);
  }
});
