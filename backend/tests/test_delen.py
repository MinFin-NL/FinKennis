"""Een kennisbank delen: leden zien alle documenten en gesprekken; beheren blijft bij de
eigenaar."""

from test_auth import oidc  # noqa: F401  (fixture)
from test_gebruikers import ANNA, BRAM, als, kc  # noqa: F401  (kc is een fixture)

DOC = b"# Thuiswerken\n\nDe vergoeding is 2,40 euro per dag.\n"
CAROL = als("carol", "gebruiker")


async def _gedeelde_kennisbank(client, kc) -> dict:  # noqa: F811
    kb = (await client.post("/api/v1/kennisbanken", json={"naam": "HR"}, headers=ANNA)).json()
    r = await client.post(
        f"/api/v1/kennisbanken/{kb['id']}/leden", json={"email": "Bram@example.org"}, headers=ANNA
    )
    assert r.status_code == 201, r.text
    assert r.json()["sub"] == "bram"
    assert r.json()["email"] == "bram@example.org"
    return kb


async def test_lid_ziet_kennisbank_documenten_en_gesprekken(client, kc):  # noqa: F811
    kb = await _gedeelde_kennisbank(client, kc)
    basis = f"/api/v1/kennisbanken/{kb['id']}"
    await client.post(
        f"{basis}/documenten", files=[("bestanden", ("a.md", DOC, "text/markdown"))], headers=ANNA
    )
    van_anna = (await client.post(f"{basis}/gesprekken", json={}, headers=ANNA)).json()
    await client.post(
        f"/api/v1/gesprekken/{van_anna['id']}/berichten", json={"inhoud": "Hoi"}, headers=ANNA
    )

    lijst = (await client.get("/api/v1/kennisbanken", headers=BRAM)).json()
    assert [(k["naam"], k["eigen"], k["ownerNaam"]) for k in lijst] == [
        ("HR", False, "anna@example.org")
    ]
    eigen = (await client.get("/api/v1/kennisbanken", headers=ANNA)).json()
    assert eigen[0]["eigen"] is True
    assert eigen[0]["aantalLeden"] == 1

    assert [
        d["bestandsnaam"] for d in (await client.get(f"{basis}/documenten", headers=BRAM)).json()
    ] == ["a.md"]
    gesprekken = (await client.get(f"{basis}/gesprekken", headers=BRAM)).json()
    assert [(g["id"], g["eigen"], g["ownerNaam"]) for g in gesprekken] == [
        (van_anna["id"], False, "anna@example.org")
    ]

    # Het lid kan in het gesprek van de eigenaar doorvragen; wie wat vroeg, blijft zichtbaar.
    r = await client.post(
        f"/api/v1/gesprekken/{van_anna['id']}/berichten", json={"inhoud": "En nu?"}, headers=BRAM
    )
    assert r.status_code == 200
    detail = (await client.get(f"/api/v1/gesprekken/{van_anna['id']}", headers=ANNA)).json()
    vragen = [(b["inhoud"], b["auteurNaam"]) for b in detail["berichten"] if b["rol"] == "user"]
    assert vragen == [("Hoi", "anna@example.org"), ("En nu?", "bram@example.org")]

    # Het lid voegt documenten toe.
    r = await client.post(
        f"{basis}/documenten",
        files=[("bestanden", ("b.md", b"# B\n\nAnder document.\n", "text/markdown"))],
        headers=BRAM,
    )
    assert r.status_code == 202

    leden = (await client.get(f"{basis}/leden", headers=BRAM)).json()
    assert [(lid["sub"], lid["eigenaar"], lid["zelf"]) for lid in leden] == [
        ("anna", True, False),
        ("bram", False, True),
    ]


async def test_beheren_blijft_bij_de_eigenaar(client, kc):  # noqa: F811
    kb = await _gedeelde_kennisbank(client, kc)
    basis = f"/api/v1/kennisbanken/{kb['id']}"
    doc = (
        await client.post(
            f"{basis}/documenten",
            files=[("bestanden", ("a.md", DOC, "text/markdown"))],
            headers=ANNA,
        )
    ).json()["toegevoegd"][0]
    van_anna = (await client.post(f"{basis}/gesprekken", json={}, headers=ANNA)).json()
    van_bram = (await client.post(f"{basis}/gesprekken", json={}, headers=BRAM)).json()

    assert (await client.patch(basis, json={"naam": "X"}, headers=BRAM)).status_code == 403
    assert (await client.delete(basis, headers=BRAM)).status_code == 403
    assert (await client.delete(f"{basis}/documenten/{doc['id']}", headers=BRAM)).status_code == 403
    r = await client.post(f"{basis}/leden", json={"email": "anna@example.org"}, headers=BRAM)
    assert r.status_code == 403
    assert (await client.delete(f"{basis}/leden/anna", headers=BRAM)).status_code == 403

    # Een gesprek verwijdert wie het begon, of de eigenaar van de kennisbank.
    r = await client.delete(f"/api/v1/gesprekken/{van_anna['id']}", headers=BRAM)
    assert r.status_code == 403
    r = await client.delete(f"/api/v1/gesprekken/{van_bram['id']}", headers=ANNA)
    assert r.status_code == 204


async def test_niet_leden_zien_niets(client, kc):  # noqa: F811
    kc.voeg_toe("carol", "carol@example.org", "gebruiker")
    kb = await _gedeelde_kennisbank(client, kc)
    gesprek = (
        await client.post(f"/api/v1/kennisbanken/{kb['id']}/gesprekken", json={}, headers=ANNA)
    ).json()

    assert (await client.get("/api/v1/kennisbanken", headers=CAROL)).json() == []
    r = await client.get(f"/api/v1/kennisbanken/{kb['id']}", headers=CAROL)
    assert r.status_code == 404
    r = await client.get(f"/api/v1/kennisbanken/{kb['id']}/leden", headers=CAROL)
    assert r.status_code == 404
    assert (
        await client.get(f"/api/v1/gesprekken/{gesprek['id']}", headers=CAROL)
    ).status_code == 404


async def test_delen_met_onbekende_zichzelf_of_dubbel(client, kc):  # noqa: F811
    kb = await _gedeelde_kennisbank(client, kc)
    url = f"/api/v1/kennisbanken/{kb['id']}/leden"

    r = await client.post(url, json={"email": "niemand@example.org"}, headers=ANNA)
    assert r.status_code == 404
    r = await client.post(url, json={"email": "anna@example.org"}, headers=ANNA)
    assert r.status_code == 400
    r = await client.post(url, json={"email": "bram@example.org"}, headers=ANNA)
    assert r.status_code == 409
    r = await client.post(url, json={"email": "geen-adres"}, headers=ANNA)
    assert r.status_code == 422


async def test_lid_weghalen_en_verlaten(client, kc):  # noqa: F811
    kc.voeg_toe("carol", "carol@example.org", "gebruiker")
    kb = await _gedeelde_kennisbank(client, kc)
    url = f"/api/v1/kennisbanken/{kb['id']}"
    await client.post(f"{url}/leden", json={"email": "carol@example.org"}, headers=ANNA)
    gesprek = (await client.post(f"{url}/gesprekken", json={}, headers=CAROL)).json()

    # Een lid haalt een ander lid niet weg, maar kan zelf vertrekken.
    assert (await client.delete(f"{url}/leden/carol", headers=BRAM)).status_code == 403
    assert (await client.delete(f"{url}/leden/bram", headers=BRAM)).status_code == 204
    assert (await client.get(url, headers=BRAM)).status_code == 404

    assert (await client.delete(f"{url}/leden/carol", headers=ANNA)).status_code == 204
    assert (await client.get(url, headers=CAROL)).status_code == 404
    # Het gesprek van het vertrokken lid blijft in de kennisbank.
    gesprekken = (await client.get(f"{url}/gesprekken", headers=ANNA)).json()
    assert [g["id"] for g in gesprekken] == [gesprek["id"]]


async def test_gebruiker_verwijderen_haalt_lidmaatschap_weg(client, kc):  # noqa: F811
    kb = await _gedeelde_kennisbank(client, kc)
    assert (await client.delete("/api/v1/gebruikers/bram", headers=ANNA)).status_code == 204
    leden = (await client.get(f"/api/v1/kennisbanken/{kb['id']}/leden", headers=ANNA)).json()
    assert [lid["sub"] for lid in leden] == ["anna"]


async def test_delen_zonder_keycloak_503(client):
    kb = (await client.post("/api/v1/kennisbanken", json={"naam": "HR"})).json()
    r = await client.post(
        f"/api/v1/kennisbanken/{kb['id']}/leden", json={"email": "bram@example.org"}
    )
    assert r.status_code == 503


async def test_volgorde_is_per_gebruiker(client, kc):  # noqa: F811
    gedeeld = await _gedeelde_kennisbank(client, kc)
    a = (await client.post("/api/v1/kennisbanken", json={"naam": "A"}, headers=ANNA)).json()
    b = (await client.post("/api/v1/kennisbanken", json={"naam": "B"}, headers=ANNA)).json()

    async def namen(wie):
        return [k["naam"] for k in (await client.get("/api/v1/kennisbanken", headers=wie)).json()]

    # Zonder gekozen volgorde: nieuwste eerst.
    assert await namen(ANNA) == ["B", "A", "HR"]

    r = await client.put(
        "/api/v1/kennisbanken/volgorde",
        json={"ids": [gedeeld["id"], a["id"], b["id"]]},
        headers=ANNA,
    )
    assert r.status_code == 204
    assert await namen(ANNA) == ["HR", "A", "B"]

    # Een kennisbank zonder plek (nieuw) komt bovenaan; Bram houdt zijn eigen volgorde, en
    # kennisbanken die hij niet ziet, slaat de API over.
    await client.post("/api/v1/kennisbanken", json={"naam": "C"}, headers=ANNA)
    assert await namen(ANNA) == ["C", "HR", "A", "B"]
    eigen = await client.post("/api/v1/kennisbanken", json={"naam": "Van Bram"}, headers=BRAM)
    r = await client.put(
        "/api/v1/kennisbanken/volgorde",
        json={"ids": [a["id"], gedeeld["id"], eigen.json()["id"]]},
        headers=BRAM,
    )
    assert r.status_code == 204
    assert await namen(BRAM) == ["HR", "Van Bram"]
    assert await namen(ANNA) == ["C", "HR", "A", "B"]
