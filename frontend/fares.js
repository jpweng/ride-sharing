"use strict";

// ---------------------------------------------------------------------
// A ticket's price that the server is still asking the price service for
// (docs/train-fares.md, "A price that is still loading"). A search doesn't
// wait for it: it marks the price as pending ("fare_pending", a key), the
// card says that the price is loading (app.js: fareHtml; combined.js), and
// this asks the server for it and shows it when it is there. The server
// waits for the service itself, a few seconds; asked FARE_TRIES times
// without a price, the card shows what there is without one.
// Loaded after app.js and combined.js, whose results and cards it uses.
// ---------------------------------------------------------------------
const FARE_TRIES = 2;

// What public transport alone costs, under a combined trip's total, is the
// option's price: as something priced ({fare, fare_pending}), like the others.
function alonePrice(m) {
  m.alonePrice = m.alonePrice || {
    get fare_pending() {
      return m.transit_alone_pending;
    },
    set fare_pending(key) {
      m.transit_alone_pending = key;
    },
    set fare(fare) {
      m.transit_alone_fare = fare || undefined;
    },
  };
  return m.alonePrice;
}

// What of a search's results has a ticket price, each with what shows it
// again: public transport for the whole trip, the public transport legs of
// the rides combined with it, and what such a trip compares its price with.
function pricedParts(data) {
  const parts = [];
  const option = data.transit_option;
  if (option && option !== STILL_SEARCHING) parts.push([option, () => renderTransitOption(option)]);
  if (Array.isArray(data.combined_matches)) {
    data.combined_matches.forEach((m) => {
      const legs = ["transit", "transit_before", "transit_after"].map((leg) => m[leg]).filter(Boolean);
      const show = () => legs[0] && legs[0].showFare && legs[0].showFare(); // the whole card (combined.js)
      legs.forEach((leg) => parts.push([leg, show]));
      if (m.transit_alone_pending) parts.push([alonePrice(m), show]);
    });
  }
  return parts;
}

// The price under a key, once the server has it: {fare}. Null to keep what
// the search gave: the server doesn't know the key any more, or can't be
// reached.
async function loadedFare(key) {
  let loaded = null;
  for (let n = 0; n < FARE_TRIES; n++) {
    let answer;
    try {
      answer = await fetchJson(`/api/fares/${key}`);
    } catch {
      break;
    }
    if (!answer.known) break;
    loaded = { fare: answer.fare };
    if (!answer.pending) break;
  }
  return loaded;
}

// Asks for the prices that are pending in the results shown, each key once
// (two trips often share a leg), and shows each where it belongs.
function loadPendingFares() {
  const results = lastResults;
  if (!results) return;
  results.fares = results.fares || new Map(); // key -> its price, on its way
  pricedParts(results.data).forEach(([part, show]) => {
    const key = part.fare_pending;
    if (!key || part.fareAsked) return;
    part.fareAsked = true;
    if (!results.fares.has(key)) results.fares.set(key, loadedFare(key));
    results.fares.get(key).then((loaded) => {
      if (loaded) part.fare = loaded.fare;
      part.fare_pending = null; // from now on the card shows what there is
      if (results === lastResults) show(); // not over another search's results
    });
  });
}

window.addEventListener("results:arrived", loadPendingFares);
