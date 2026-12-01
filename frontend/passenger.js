"use strict";

// ---------------------------------------------------------------------
// The passenger page (docs/passenger-page.md): one card with two fields,
// From and To, the time, and a Search button. A search is for now unless
// the passenger chose a time. Loaded after app.js, whose map, points,
// fields and search (findRide) it uses.
// ---------------------------------------------------------------------
const RIDE_ROLES = ["ride-origin", "ride-destination"];

// How many of the passenger's recent places an empty field offers.
const RECENT_PLACES_SHOWN = 4;

// The places of the passenger's recent searches (app.js: recentSearches),
// the latest first; for From their starts come first, for To their
// destinations. Not the place already in the other field.
function recentPlaces(role) {
  const ends = role === "ride-origin" ? ["origin", "destination"] : ["destination", "origin"];
  const other = points[RIDE_ROLES.find((r) => r !== role)];
  const places = [];
  ends.forEach((end) => {
    recentSearches.forEach((r) => {
      const place = { label: r[`${end}_name`], lat: r[`${end}_lat`], lon: r[`${end}_lon`] };
      const same = (p) => p.label === place.label || (Math.abs(p.lat - place.lat) < 1e-4 && Math.abs(p.lon - place.lon) < 1e-4);
      if (other && same({ label: other.name, lat: other.lat, lon: other.lon })) return;
      if (!places.some(same)) places.push(place);
    });
  });
  return places.slice(0, RECENT_PLACES_SHOWN).map((place) => ({ ...place, detail: t("ride.recentPlace"), kind: "point" }));
}

// What a field offers besides the places found: recent places while it's
// empty, and picking the place on the map, which opens the map.
RIDE_ROLES.forEach((role) => {
  FIELD_SUGGESTIONS[role] = (query) => [
    ...(query.trim() ? [] : recentPlaces(role)),
    {
      label: t("form.pickOnMap"),
      action: () => {
        document.getElementById(`name-${role}`).blur(); // the place picked gives the field its name
        startPicking(role);
      },
    },
  ];
  // A field left with other words than its place's name (emptied, half
  // typed, the map closed without picking) shows that place again: it is
  // still the one the search uses.
  document.getElementById(`name-${role}`).addEventListener("blur", (e) => {
    if (points[role] && e.target.value.trim() !== points[role].name) e.target.value = points[role].name;
  });
});

// From and To change places.
document.getElementById("ride-swap").addEventListener("click", () => {
  const [from, to] = RIDE_ROLES.map((role) => getPoint(role, `name-${role}`));
  const [fromInput, toInput] = RIDE_ROLES.map((role) => document.getElementById(`name-${role}`));
  [fromInput.value, toInput.value] = [toInput.value, fromInput.value];
  RIDE_ROLES.forEach(clearPoint);
  if (to) setPointCoords("ride-origin", to.lat, to.lon, to.name, to.kind);
  if (from) setPointCoords("ride-destination", from.lat, from.lon, from.name, from.kind);
});

// ---------------------------------------------------------------------
// A search starts when the passenger asks for one: the Search button, or
// Enter in the form. Filling the form in starts none: a search asks the
// roads and the timetable for every drive it looks at, and the place, the
// date, the hour and the minutes would each be one. It is for now (to
// arrive by a time: in an hour), unless the passenger chose a time that is
// still ahead.
// ---------------------------------------------------------------------
// The form still says what the search shown was for.
let tripSearched = false;
// A search asked for while the page wasn't the one shown: it starts when it is.
let rideSearchOwed = false;

// "Arrive by" without a time chosen: an hour from now (nobody arrives by now).
const ARRIVE_BY_DEFAULT_MS = 60 * 60 * 1000;

const ridePage = () => document.getElementById("page-ride");

// No results on the page, and none to come from a search still running.
function resultsGone() {
  searchNumber++; // an answer still on its way isn't shown
  lastResults = null;
  ["ride-status", "ride-ask-status"].forEach(hideStatus);
  document.getElementById("ride-results").hidden = true;
  ["ride-matches", "ride-combined", "ride-transit"].forEach((id) => (document.getElementById(id).innerHTML = ""));
  resultsLayer.clearLayers();
}

// The form says something else than the search shown: its results go at
// once. What was found is for another trip or another day, and so are its
// links and buttons (a ticket on SBB for that day, a seat on that day's
// drive). The next search is the passenger's to ask for.
function formChanged() {
  hideStatus("ride-status");
  if (RIDE_ROLES.every((role) => points[role])) document.getElementById("ride-when").hidden = false;
  rideSearchOwed = false;
  if (!tripSearched) return;
  tripSearched = false;
  resultsGone();
}

// Without a time chosen, or with one that has passed, a search is for now;
// to arrive by a time, for in an hour. Now in Switzerland (app.js:
// swissNow), whatever time the device is set to.
function timeForNow() {
  if (rideTimeChosen && new Date(getDateTime("ride")) > swissNow()) return;
  rideTimeChosen = false;
  const arriving = document.getElementById("ride-time-kind").value === "arrive";
  setDateTime("ride", new Date(swissNow().getTime() + (arriving ? ARRIVE_BY_DEFAULT_MS : 0)));
}

// The end of the trip that isn't chosen yet, if any. Words typed in a field
// without choosing a place are not one: the search would be for the place
// chosen before.
function missingEnd() {
  return RIDE_ROLES.find((role) => {
    const input = document.getElementById(`name-${role}`);
    return !points[role] || (document.activeElement === input && input.value.trim() !== points[role].name);
  });
}

// The search the passenger asked for. False when an end of the trip is
// missing: the page says which, and its field takes the focus.
function startSearch() {
  const missing = missingEnd();
  if (missing) {
    showStatus("ride-status", t(missing === "ride-origin" ? "form.needOrigin" : "form.needDestination"), false);
    document.getElementById(`name-${missing}`).focus();
    return false;
  }
  if (!ridePage().classList.contains("active")) {
    rideSearchOwed = true; // when the page shows (below)
    return true;
  }
  rideSearchOwed = false;
  timeForNow();
  document.getElementById("ride-when").hidden = false;
  tripSearched = true;
  ridePage().classList.add("trip-searched");
  rememberTrip();
  findRide();
  return true;
}

document.getElementById("ride-search").addEventListener("click", startSearch);

// Enter anywhere in the form, except where it does something else: on a
// place highlighted in a field's list (it chooses the place) and on a button.
document.querySelector("#page-ride .trip-bar").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.defaultPrevented || e.repeat || e.target.closest("button")) return;
  e.preventDefault();
  // Out of the field: its list closes, and a phone's keyboard makes way for the results.
  if (startSearch() && e.target.matches("input[type=text]")) e.target.blur();
});

window.addEventListener("point:set", (e) => {
  if (RIDE_ROLES.includes(e.detail.role)) formChanged();
});

// A trip put in the form by a click that asks for its search (app.js:
// repeatSearch, for a ride request).
window.addEventListener("ride:search", startSearch);

// Signed in: the search shown again, now with the drivers' names. Signed
// out (or the account deleted): the trip goes, from the page and from the
// browser.
window.addEventListener("user:changed", () => {
  if (!currentUser) clearTrip();
  else if (tripSearched) startSearch();
});

// Leave at / Arrive by: the same time now stands for the other end of the
// trip; a time nobody chose becomes the one a search would be for.
document.getElementById("ride-time-kind").addEventListener("change", () => {
  timeForNow();
  formChanged();
});

["ride-date", "ride-hour", "ride-minute"].forEach((id) => {
  document.getElementById(id).addEventListener("change", () => {
    rideTimeChosen = true;
    formChanged();
  });
});

// ---------------------------------------------------------------------
// The last trip searched is remembered in this browser, on the device only,
// for TRIP_KEPT_MS: the search page comes back with it after a reload, and
// in the tab the emailed sign-in link opens. Signing out forgets it. The
// privacy page says so.
// ---------------------------------------------------------------------
const TRIP_STORAGE_KEY = "rideandrail.trip";
const TRIP_KEPT_MS = 24 * 60 * 60 * 1000;

function rememberTrip() {
  const [origin, destination] = RIDE_ROLES.map((role) => getPoint(role, `name-${role}`));
  const trip = {
    saved: Date.now(),
    origin,
    destination,
    kind: document.getElementById("ride-time-kind").value,
    time: rideTimeChosen ? getDateTime("ride") : null, // otherwise the search is for now
  };
  try {
    localStorage.setItem(TRIP_STORAGE_KEY, JSON.stringify(trip));
  } catch {
    // storage unavailable (private window etc.): the trip just isn't remembered
  }
}

function forgetTrip() {
  try {
    localStorage.removeItem(TRIP_STORAGE_KEY);
  } catch {
    // nothing was kept
  }
}

// The trip remembered, if it is still fresh and looks like one.
function rememberedTrip() {
  const place = (p) => p && typeof p.name === "string" && p.name.length <= 200
    && Number.isFinite(p.lat) && Math.abs(p.lat) <= 90 && Number.isFinite(p.lon) && Math.abs(p.lon) <= 180;
  try {
    const trip = JSON.parse(localStorage.getItem(TRIP_STORAGE_KEY));
    if (trip && Date.now() - trip.saved < TRIP_KEPT_MS && place(trip.origin) && place(trip.destination)) return trip;
  } catch {
    // unreadable: as if there were none
  }
  forgetTrip();
  return null;
}

// Into the empty search page: the trip remembered, and its search again.
// It is the search the passenger asked for, on a page that was reloaded or
// opened again (the tab of the emailed sign-in link).
function restoreTrip() {
  const inputs = RIDE_ROLES.map((role) => document.getElementById(`name-${role}`));
  if (RIDE_ROLES.some((role) => points[role]) || inputs.some((input) => input.value.trim())) return;
  const trip = rememberedTrip();
  if (!trip) return;
  document.getElementById("ride-time-kind").value = trip.kind === "arrive" ? "arrive" : "depart";
  if (typeof trip.time === "string" && new Date(trip.time) > swissNow()) {
    setDateTime("ride", new Date(trip.time));
    rideTimeChosen = true;
  }
  [trip.origin, trip.destination].forEach((p, i) => {
    inputs[i].value = p.name;
    setPointCoords(RIDE_ROLES[i], p.lat, p.lon, p.name, ["place", "poi", "address"].includes(p.kind) ? p.kind : "point");
  });
  startSearch();
}

// The search page as when first opened.
function clearTrip() {
  forgetTrip();
  rideSearchOwed = false;
  tripSearched = false;
  ridePage().classList.remove("trip-searched");
  RIDE_ROLES.forEach((role) => {
    clearPoint(role);
    document.getElementById(`name-${role}`).value = "";
  });
  rideTimeChosen = false;
  document.getElementById("ride-time-kind").value = "depart";
  document.getElementById("ride-when").hidden = true;
  resultsGone();
}

// Hooking into app.js's page: the remembered trip comes back when the search
// page shows empty, and a search asked for while another page was shown
// starts now.
{
  const showRidePage = PAGES.ride.onShow;
  PAGES.ride.onShow = (...args) => {
    showRidePage(...args);
    restoreTrip();
    if (rideSearchOwed) startSearch();
  };
  // app.js may have shown the page before this script ran.
  if (document.getElementById("page-ride").classList.contains("active")) restoreTrip();
}
