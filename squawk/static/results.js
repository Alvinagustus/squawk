"use strict";

const make = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
const verdict = (n) => (n === null ? "no answer" : n ? `${n} short` : "it fits");
const mark = (n, truth) => `${verdict(n)}, ${n === truth ? "right" : "wrong"}`;

fetch("results.json").then((response) => response.json()).then(({ rounds }) => {
  rounds.forEach((round, i) => {
    const { quiet, crowd } = round.totals;
    const box = make("section", "");
    box.append(
      make("h2", `Round ${i + 1}${i === rounds.length - 1 ? ", the latest" : ""}`),
      make("p", `Quiet room: Squawk ${quiet.squawk} of ${round.nights}, the AI model alone ${quiet.alone}. Three people talking: Squawk ${crowd.squawk}, the AI model alone ${crowd.alone}.`),
      ...round.rows.map((row) => {
        const night = make("article", "");
        night.append(
          make("p", `Said: ${row.said}`),
          make("p", `Right answer: ${verdict(row.truth)}.`),
          make("p", `Quiet room: ${mark(row.quiet.squawk, row.truth)}. Heard: ${row.quiet.heard}`),
          make("p", `Three people talking: ${mark(row.crowd.squawk, row.truth)}. Heard: ${row.crowd.heard}`),
        );
        return night;
      }),
    );
    document.getElementById("rounds").append(box);
  });
});
