# Changelog

Alle noemenswaardige wijzigingen aan dit project staan in dit bestand.

Het formaat is gebaseerd op [Keep a Changelog](https://keepachangelog.com/nl/1.1.0/) en dit
project volgt [Semantic Versioning](https://semver.org/lang/nl/).

## [Unreleased]

### Toegevoegd

- Inventarisaties: een volledige lijst uit alle documenten, zoals alle genoemde rapportages
  (tab "Inventarisaties", `/kennisbanken/{id}/inventarisaties`). Een worker leest elk document
  helemaal, sectie voor sectie, zonder maximum per document. De code controleert of elk citaat
  letterlijk in het document staat en markeert de rest. Dubbele vermeldingen worden één rij, met
  alle bronnen erbij. De dekking (gelezen, mislukt) komt uit de database; mislukte documenten
  zijn opnieuw te lezen. Downloaden als CSV. Vraagt iemand in de chat om een volledige lijst, dan
  geeft de chat een snel antwoord uit de beste bronnen en stelt een inventarisatie voor (event
  `inventarisatie`). In te stellen met `INVENTARISATIE_SECTIE_TOKENS`. Migratie `0007`.
- Praten over een inventarisatie: knop "Stel een vraag over deze lijst" bij een lijst die klaar
  is. Het gesprek opent in een paneel over de lijst; de tabel blijft erachter staan en het
  invoerveld blijft onderin het paneel staan. Het antwoord komt uit de rijen en verwijst naar de
  rijnummers in de tabel; een klik op een nummer scrollt naar die rij en markeert hem. Is de lijst
  te lang voor één aanroep, dan gaat hij in delen langs het taalmodel, zodat elke rij bekeken
  wordt; tellingen komen uit de code. Gesprekken over een lijst staan bij die lijst en niet op het
  tabblad Chat. In te stellen met `INVENTARISATIE_CHAT_TOKENS`, `INVENTARISATIE_DEEL_TOKENS` en
  `INVENTARISATIE_CHAT_GELIJKTIJDIG`. Migratie `0009`.
- Dekking per antwoord: onder elk antwoord in de chat staat uit hoeveel documenten stukken
  bekeken zijn, met een lijst van wat bekeken, mislukt en niet bekeken is. Vraagt iemand welke
  documenten het vorige antwoord gebruikte, dan komt het antwoord uit die bewaarde gegevens en
  niet van het taalmodel; dat noemde de bronnen van de nieuwe vraag. Migratie `0008`.
- De chat zegt bij een nieuw gesprek, onder het invoerveld en onder brede antwoorden dat hij niet
  alle documenten bekijkt, en verwijst naar de inventarisatie.
- Volgorde van de kennisbanken in de zijbalk wijzigen door te slepen (knop "Volgorde
  wijzigen"; met het toetsenbord via de sleepgreep en de pijltjestoetsen). De volgorde is per
  gebruiker, ook voor gedeelde kennisbanken, en wordt bewaard via `PUT /kennisbanken/volgorde`.
  Een nieuwe of net gedeelde kennisbank staat bovenaan. Migratie `0006`.
- Kennisbanken delen. De eigenaar deelt een kennisbank op e-mailadres met een andere gebruiker
  (`/kennisbanken/{id}/leden`). Leden zien alle documenten en alle gesprekken, ook die van vóór
  het delen, voegen documenten toe en vragen door in elkaars gesprekken; bij elke vraag staat
  wie hem stelde. Wijzigen, verwijderen, documenten verwijderen en delen blijft bij de
  eigenaar. Een gesprek verwijdert wie het begon of de eigenaar. Migratie `0005`.
- Vragen over alle documenten (map-reduce). Een eerste stap met het taalmodel bepaalt per vraag
  de zoekvraag, of alle documenten gelezen moeten worden ("in hoeveel documenten…", een
  overzicht over alles) en welke termen te tellen. Zo ja, dan worden documenten met een
  gezochte term gelezen, aangevuld met de best passende tot `ALLES_MAX_DOCUMENTEN` (40), per
  groepje van `ALLES_TOKENS_PER_AANROEP` tokens, `ALLES_GELIJKTIJDIG` tegelijk. Het antwoord komt
  uit wat elk document over de vraag zegt. De chat toont de voortgang (event `voortgang`).
- Exacte telling van termen: in welke documenten een term voorkomt, en in hoeveel fragmenten,
  geteld met full-text in alle documenten (lange woorden ook als begin van een woord, voor
  meervouden). Het model krijgt de telling en mag zelf geen bronnen tellen.

- Eén chat in plaats van de modi Vraag en Inzichten. Bij elke vraag krijgt de assistent de
  bronnen waar eerdere antwoorden naar verwezen (doorpraten), de gevonden fragmenten en de
  inzichten, verspreid over de documenten (hooguit `INZICHTEN_PER_DOCUMENT_IN_ANTWOORD` per
  document). Voorgestelde vragen boven het invoerveld. In te stellen met `CHAT_*`.
- Verbanden tussen documenten: bij een vraag naar wat opvalt noemt de assistent wat terugkomt,
  wat verandert en wat elkaar tegenspreekt, met bronnen uit elk document.
- Zoeken per document: naast de beste treffers van de hele kennisbank krijgt de assistent per
  document de beste fragmenten, uit de `CHAT_DOCUMENTEN` documenten die het best bij de vraag
  passen (`CHAT_PER_DOCUMENT` per document). Zo kan hij documenten vergelijken op tekst, ook
  over iets wat niet als inzicht bewaard is.
- Meedenken: bij een waarom- of betekenisvraag mag de assistent eigen redenering en algemene
  kennis geven, altijd apart onder "Meedenken" en in de chat getoond als "niet uit de
  documenten". Feiten uit de documenten houden een bron.

- Inzichten: na het verwerken leest het taalmodel elk document helemaal, sectie voor sectie,
  en bewaart de opvallende bevindingen (cijfers, risico's, besluiten, afwijkingen,
  tegenstrijdigheden) met de fragmenten waar ze op steunen. In de chat kiest de modus
  "Inzichten" daaruit, ook als een bevinding diep in een document staat. Gewone vragen
  vinden fragmenten nu ook via de inzichten. Bestaande documenten krijgen hun inzichten
  alsnog. In te stellen met `INZICHTEN_*`.
- Eerdere antwoorden in het gesprek tellen niet meer als bron; bij een vervolgvraag telt
  alleen wat de bronnen van dat moment zeggen.
- Uitrollen naar Azure Container Apps via Azure DevOps (`azure-pipelines.yml`, `azure/main.bicep`),
  naast de invulhulp, met een eigen pgvector-database en de realm `finkennis` op de gedeelde
  Keycloak. Dockerfiles voor backend en frontend.
- Backup van de Azure-database: elke nacht en vóór elke deploy een `pg_dump` naar Azure
  Files, die Postgres na een herstart vanzelf terugzet.
- Azure OpenAI als taalmodel (`LLM_PROVIDER=azure_openai`), met dezelfde deployments als de
  invulhulp. Ollama blijft de standaard voor lokaal gebruik.
- Kennisbanken aanmaken, bewerken en verwijderen.
- Documenten uploaden (PDF, DOCX, PPTX, XLSX, ODT, HTML, Markdown, tekst, CSV). Ze worden op
  de achtergrond ingelezen met docling, structuurbewust gechunkt en ge-embed via Ollama.
- Dubbele uploads worden herkend aan hun sha256.
- Hybride zoeken met pgvector en Nederlandse full-text, samengevoegd met Reciprocal Rank Fusion.
- Chat met gestreamde antwoorden en bronverwijzingen (bestand, pagina, kopje); eerdere
  gesprekken blijven bewaard.
- Vervolgvragen in een gesprek: een vraag als "en voor deeltijders?" wordt met het eerdere
  gesprek herschreven tot een zelfstandige zoekvraag, zodat de juiste bronnen gevonden worden.
- Landingspagina met "Inloggen met SSO" voor wie nog niet is ingelogd, in de stijl van de
  invulhulp. Na het inloggen een accountmenu met naam, e-mail en uitloggen.
- Twee rollen: `gebruiker` (eigen kennisbanken en gesprekken) en `beheerder` (daarnaast
  gebruikersbeheer). De rol komt uit het access token van Keycloak.
- Gebruikersbeheer voor beheerders: gebruikers aanmaken met een tijdelijk wachtwoord,
  wachtwoord resetten, beheerdersrol toekennen of afnemen, (de)activeren en verwijderen. Bij
  verwijderen gaan ook de kennisbanken, documenten en gesprekken van die gebruiker weg. Loopt
  via de Keycloak Admin REST API met een service account (`finkennis-admin`).

### Opgelost

- Vragen over alle documenten: mislukte documenten telden mee als gelezen. Een mislukt groepje
  wordt nu nog een keer gelezen, elk document apart; wat dan nog mislukt, telt niet mee.
- Word-bestanden met verborgen XML-commentaar of een verwerkingsinstructie worden weer ingelezen.
  docling liep daarop vast ("Pipeline SimplePipeline failed") of sloeg zonder melding de tekst in
  een tabelcel over; docling gaat van 2.144.0 naar 2.159.2. Lukt inlezen niet, dan noemt de
  foutmelding nu de onderliggende oorzaak en wat je kunt proberen.
- ODT-bestanden worden nu echt ingelezen; het pakket dat docling daarvoor nodig heeft, ontbrak.

### Gewijzigd

- Inzichten bij een vraag worden gekozen op gelijkenis met de vraag, met alleen een kleine
  voorsprong voor belang. Voorheen telde een ranglijst op belang even zwaar; die hing niet van
  de vraag af, waardoor bij veel documenten elk antwoord grotendeels hetzelfde lijstje kreeg.
  `CHAT_EERDERE_BRONNEN` gaat van 8 naar 4, zodat een gesprek minder blijft hangen in de
  bronnen van eerdere antwoorden.
- Eerst documenten kiezen, dan inzichten en fragmenten. Bij een vraag worden alle documenten
  gerangschikt op hun beste fragment, hun beste inzicht en het gemiddelde van hun inzichten;
  uit de beste `INZICHTEN_DOCUMENTEN` (20) gaan elk `INZICHTEN_PER_DOCUMENT_IN_ANTWOORD` (2,
  was 6) inzichten mee, en uit de beste `CHAT_DOCUMENTEN` ook fragmenten. `INZICHTEN_IN_ANTWOORD`
  vervalt. Onder een inzicht staan 400 in plaats van 600 tekens uit de tekst. Ziet het model niet
  alle documenten, dan staat boven de bronnen uit hoeveel van de documenten ze komen.
- Het chatmodel wordt aangesproken via Pydantic AI in plaats van een eigen Ollama-client.
  Embeddings en de health-check gaan nog rechtstreeks naar de Ollama-API.
- Interface met het NLDD Designsysteem, ook bruikbaar op mobiel.
- Optionele login via OIDC (Keycloak). Elke gebruiker ziet alleen zijn eigen kennisbanken.
- REST-API volgens de NL GOV API Design Rules, met OpenAPI-specificatie.
- DISCLAIMER.md, een verantwoording van het AI-gebruik (`docs/ai-verantwoording.md`) en een
  vaste melding in de chat dat antwoorden door AI worden gemaakt.
- Oranje statusbalk bovenaan de app, gelijk aan de invulhulp: bètaversie, met contactadres van
  het Innovatieteam MinFin.
