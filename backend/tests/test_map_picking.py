"""
Picking a place on the map (app.js): a click proposes what is there, a named
place or the address, in a card; "Use this place" takes it. Static checks of
the script and the texts; the behaviour itself runs in the browser.
"""
import json
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
APP = (FRONTEND / "app.js").read_text()


def test_a_click_proposes_a_place_instead_of_setting_the_point():
    handler = APP[APP.index('map.on("click", async (e) => {'):APP.index("function proposePlace(")]
    assert "placesAt(lat, lng)" in handler and "proposePlace(role, popup, marker, places)" in handler
    # The point is set by "Use this place" only.
    assert "setPointCoords" not in handler
    use = APP[APP.index("function usePlace("):APP.index("function setPointCoords(")]
    assert "setPointCoords(role, place.lat, place.lon, place.label, place.kind)" in use


def test_places_come_from_the_sites_own_index_as_the_privacy_page_says():
    assert 'const PLACES_AT_URL = "/api/places/at";' in APP and 'const PLACES_URL = "/api/places";' in APP
    # No other server is told what is typed for a named place, or where the map was clicked.
    assert "photon" not in APP.lower() and "komoot" not in APP.lower()
    privacy = (FRONTEND / "privacy.html").read_text()
    assert "photon" not in privacy.lower() and "komoot" not in privacy.lower()
    # Each language says that the places come from the site's own server, and no other.
    assert len(re.findall(r"(our own server|unserem eigenen Server|notre propre serveur|dal nostro server), (which|der|qui|che)", privacy)) == 4
    assert len(re.findall(r"(no other service is asked|kein\s+anderer Dienst angefragt|aucun autre service n'est interrogé|interrogato nessun altro servizio)", privacy)) == 4


def test_the_index_is_asked_in_the_pages_language():
    # Italian too: Photon refused it. The country's name comes in that language.
    assert APP.count("lang=${I18N.lang()}") == 3  # the two questions to the index, and geo.admin.ch
    assert "radius=${reach.toFixed(0)}" in APP  # in metres


def test_the_cards_buttons_act_once_the_click_is_over():
    # A button removed from the card during its own click would count as a
    # click on the map (Leaflet looks for the card around the button).
    card = APP[APP.index("function proposePlace("):APP.index("function usePlace(")]
    assert "setTimeout(() => usePlace(role, place), 0)" in card
    assert re.search(r'button\.addEventListener\("click", \(\) => setTimeout\(', card)


def test_texts_in_every_language():
    keys = {"map.useThisPlace", "map.nearby", "map.station"}
    for lang in ("en", "de", "fr", "it"):
        texts = json.loads((FRONTEND / "i18n" / lang / "map.json").read_text())
        assert keys <= texts.keys(), lang
        assert "{name}" in texts["map.station"], lang
