<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue';
import { api, stelVraag, type Gesprek, type Inventarisatie, type Kennisbank, type LijstBericht, type LijstDekking, type RijBron, type Voortgang } from '../api';
import AntwoordTekst from './AntwoordTekst.vue';
import BevestigDialog from './BevestigDialog.vue';
import ChatInvoer from './ChatInvoer.vue';

// Praten over de lijst van een inventarisatie. Anders dan in ChatTab komt het antwoord uit de
// rijen van de lijst, en is een bron een rij. Het gesprek staat in een sheet over de lijst: de
// tabel blijft erachter staan, en een klik op een rijnummer toont die rij in de tabel.
const props = defineProps<{ kennisbank: Kennisbank; inventarisatie: Inventarisatie; mijnNaam: string | null; open: boolean }>();
const emit = defineEmits<{ rij: [bron: RijBron]; close: [] }>();

const SUGGESTIES = [
  'Vat deze lijst kort samen',
  'Wat zijn de belangrijkste rijen, en waarom?',
  'Welke rijen komen in de meeste documenten voor?',
];

const gedeeld = computed(() => !props.kennisbank.eigen || props.kennisbank.aantalLeden > 0);
const gesprekken = ref<Gesprek[]>([]);
const actief = ref<Gesprek | null>(null);
const berichten = ref<LijstBericht[]>([]);
const bezig = ref(false);
const voortgang = ref<Voortgang | null>(null);
const fout = ref<string | null>(null);
const teVerwijderen = ref<Gesprek | null>(null);
const wortel = ref<HTMLElement | null>(null);
let controller: AbortController | null = null;

async function laadGesprekken() {
  try {
    gesprekken.value = await api.gesprekken(props.kennisbank.id, props.inventarisatie.id);
  } catch (e) {
    fout.value = (e as Error).message;
  }
}

async function openGesprek(g: Gesprek) {
  fout.value = null;
  try {
    const detail = await api.lijstGesprek(g.id);
    actief.value = detail;
    berichten.value = detail.berichten;
    koppelScroll();
    volg = true;
    scrollNaarEinde();
  } catch (e) {
    fout.value = (e as Error).message;
  }
}

function nieuw() {
  controller?.abort();
  actief.value = null;
  berichten.value = [];
  fout.value = null;
  laadGesprekken();
}

function magVerwijderen(g: Gesprek) {
  return g.eigen || props.kennisbank.eigen;
}

async function verwijder() {
  const g = teVerwijderen.value;
  if (!g) return;
  try {
    await api.verwijderGesprek(g.id);
    if (actief.value?.id === g.id) nieuw();
    else await laadGesprekken();
  } catch (e) {
    fout.value = (e as Error).message;
  }
}

function bericht(rol: 'user' | 'assistant', inhoud: string): LijstBericht {
  const nu = new Date().toISOString();
  return {
    id: `${rol}-${nu}`,
    rol,
    auteurNaam: rol === 'user' ? props.mijnNaam : null,
    inhoud,
    bronnen: [],
    dekking: null,
    createdAt: nu,
  };
}

// De sheet zet de pagina erin in geneste scrollmodus; die pagina is dus altijd de scroller en
// de sticky footer met het invoerveld blijft onderaan staan, ook op een smal scherm.
type Pagina = HTMLElement & { scrollTarget?: HTMLElement; scrollEventTarget?: EventTarget };
function pagina(): Pagina | null {
  return (wortel.value?.closest('nldd-page') as Pagina | null) ?? null;
}
function scroller(): HTMLElement | null {
  return pagina()?.scrollTarget ?? null;
}

function scrollNaarEinde() {
  nextTick(() => {
    const s = scroller();
    if (s) s.scrollTop = s.scrollHeight;
  });
}

// Meescrollen met het antwoord tot de gebruiker zelf omhoog scrolt; wie weer helemaal onderaan
// komt, volgt weer. Zelfde aanpak als ChatTab: een drempel ("dicht bij de bodem") werkt niet,
// want een kleine scrollstap omhoog valt daarbinnen en het volgende token trekt je terug.
let volg = true;
let vorigeTop = 0;
let vorigeHoogte = 0;
function opScroll() {
  const s = scroller();
  if (!s) return;
  // Krimpt de inhoud even, dan zakt scrollTop ook zonder dat iemand scrolt; dat telt niet.
  // Wie naar beneden scrolt, hoeft het groeiende antwoord niet tot op de pixel in te halen.
  const afstand = s.scrollHeight - s.scrollTop - s.clientHeight;
  const omhoog = s.scrollTop < vorigeTop - 1 && s.scrollHeight >= vorigeHoogte;
  if (omhoog) volg = false;
  else if (afstand < 8 || (s.scrollTop > vorigeTop && afstand < 64)) volg = true;
  vorigeTop = s.scrollTop;
  vorigeHoogte = s.scrollHeight;
}
// Wiel, toetsen en vegen stoppen het volgen meteen, nog voor het scroll-event: die scrollen
// vloeiend, dus de eerste stap is nog "onderaan" en het volgende token zou je terugtrekken.
function opWiel(e: WheelEvent) {
  if (e.deltaY < 0) volg = false;
}
const omhoogToetsen = new Set(['ArrowUp', 'PageUp', 'Home']);
function opToets(e: KeyboardEvent) {
  if (!props.open) return;
  // In het invoerveld verplaatsen pijltjes de cursor, niet de pagina.
  if ((e.target as Element).closest?.('nldd-multi-line-text-field')) return;
  if (omhoogToetsen.has(e.key) || (e.key === ' ' && e.shiftKey)) volg = false;
}
let vingerY = 0;
function opAanraken(e: TouchEvent) {
  vingerY = e.touches[0]?.clientY ?? 0;
}
function opVegen(e: TouchEvent) {
  const y = e.touches[0]?.clientY ?? vingerY;
  if (y > vingerY) volg = false;
  vingerY = y;
}
let gekoppeld: EventTarget | null = null;
function koppelScroll() {
  const doel = pagina()?.scrollEventTarget ?? null;
  if (doel === gekoppeld) return;
  gekoppeld?.removeEventListener('scroll', opScroll);
  doel?.addEventListener('scroll', opScroll, { passive: true });
  gekoppeld = doel;
}

// De sheet zet bij het openen zelf de focus neer; daarna mag de cursor in het invoerveld staan.
function focusInvoer() {
  wortel.value?.closest('nldd-sheet')?.querySelector<HTMLElement>('nldd-multi-line-text-field')?.focus();
}

async function verstuur(vraag: string) {
  if (bezig.value) return;
  fout.value = null;
  voortgang.value = null;
  bezig.value = true;
  const mijn = new AbortController();
  controller = mijn;
  try {
    const gesprek = actief.value ?? (await api.maakGesprek(props.kennisbank.id, props.inventarisatie.id));
    actief.value = gesprek;
    berichten.value.push(bericht('user', vraag), bericht('assistant', ''));
    // Via de reactieve array muteren, zodat Vue elke token ziet.
    const antwoord = berichten.value[berichten.value.length - 1];
    koppelScroll();
    volg = true;
    scrollNaarEinde();
    await stelVraag<RijBron, LijstDekking>(
      gesprek.id,
      vraag,
      {
        bronnen: (b) => (antwoord.bronnen = b),
        dekking: (d) => (antwoord.dekking = d),
        voortgang: (v) => (voortgang.value = v),
        token: (t) => {
          antwoord.inhoud += t;
          if (volg) scrollNaarEinde();
        },
      },
      mijn.signal,
    );
  } catch (e) {
    if ((e as Error).name !== 'AbortError') fout.value = (e as Error).message;
  } finally {
    bezig.value = false;
    controller = null;
  }
}

// Alleen de rijen waar het antwoord echt naar verwijst.
function geciteerd(b: LijstBericht) {
  const nummers = new Set([...b.inhoud.matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1])));
  return b.bronnen.filter((bron) => nummers.has(bron.nummer));
}

function klaar(i: number) {
  return !(bezig.value && i === berichten.value.length - 1);
}

function plek(b: RijBron) {
  const meer = b.aantalDocumenten - 1;
  return (
    b.bestandsnaam +
    (b.pagina ? `, pagina ${b.pagina}` : '') +
    (meer > 0 ? ` en ${meer} ${meer === 1 ? 'ander document' : 'andere documenten'}` : '')
  );
}

// De aantallen telt de server, niet het taalmodel; welke rijen passen, kiest het model wel.
function dekkingTekst(d: LijstDekking) {
  const delen = [`${d.rijenTotaal - d.rijenNietBekeken} van ${d.rijenTotaal} rijen bekeken`];
  if (d.rijenPassend !== null) {
    delen.push(`${d.rijenPassend} passen bij je vraag`);
  }
  if (d.rijenNietBekeken) delen.push(`${d.rijenNietBekeken} mislukt`);
  return delen.join(' · ');
}

function datum(iso: string) {
  return new Date(iso).toLocaleString('nl-NL', { dateStyle: 'medium', timeStyle: 'short' });
}

onMounted(() => {
  laadGesprekken();
  const p = pagina();
  p?.addEventListener('wheel', opWiel, { passive: true });
  window.addEventListener('keydown', opToets);
  p?.addEventListener('touchstart', opAanraken, { passive: true });
  p?.addEventListener('touchmove', opVegen, { passive: true });
});
onUnmounted(() => {
  const p = pagina();
  p?.removeEventListener('wheel', opWiel);
  window.removeEventListener('keydown', opToets);
  p?.removeEventListener('touchstart', opAanraken);
  p?.removeEventListener('touchmove', opVegen);
  gekoppeld?.removeEventListener('scroll', opScroll);
});
</script>

<template>
  <Teleport to="body">
    <nldd-sheet placement="right" width="560px" :open="open" @open="focusInvoer" @close="emit('close')">
      <nldd-page sticky-header sticky-footer accessible-label="Gesprek over de lijst">
        <nldd-top-title-bar slot="header" text="Vraag over deze lijst" dismiss-text="Sluit"></nldd-top-title-bar>

        <nldd-container ref="wortel" gap="24" padding="16">
          <nldd-container v-if="actief" layout="wrap" gap="8">
            <nldd-button appearance="secondary" start-icon="plus" text="Nieuw gesprek" @click="nieuw"></nldd-button>
            <nldd-button
              v-if="magVerwijderen(actief)"
              appearance="secondary"
              start-icon="trash"
              text="Verwijder gesprek"
              :disabled="bezig"
              @click="teVerwijderen = actief"
            ></nldd-button>
          </nldd-container>

          <nldd-banner v-if="fout" variant="critical" text="Er ging iets mis" :supporting-text="fout" dismissible @dismiss="fout = null"></nldd-banner>

          <nldd-container v-if="!actief" gap="16" horizontal-alignment="center">
            <nldd-inline-dialog
              icon="sparkles"
              text="Stel een vraag over deze lijst"
              supporting-text="Vraag om een samenvatting, of naar rijen over een onderwerp of organisatie. Het antwoord komt uit de lijst en verwijst naar de rijnummers; klik erop om de rij in de tabel te zien."
            ></nldd-inline-dialog>
            <nldd-container layout="wrap" gap="8" horizontal-alignment="center">
              <nldd-button
                v-for="s in SUGGESTIES"
                :key="s"
                appearance="neutral-tinted"
                size="sm"
                start-icon="sparkles"
                :text="s"
                :disabled="bezig"
                @click="verstuur(s)"
              ></nldd-button>
            </nldd-container>
          </nldd-container>

          <nldd-container v-else gap="24" role="log" aria-live="polite" aria-label="Gesprek over de lijst">
            <template v-for="(b, i) in berichten" :key="b.id">
              <nldd-box v-if="b.rol === 'user'" background="accent-tinted">
                <nldd-container padding="12" gap="8">
                  <nldd-text v-if="gedeeld && b.auteurNaam" size="sm" color="secondary">{{ b.auteurNaam }}</nldd-text>
                  <span class="vraag-tekst">{{ b.inhoud }}</span>
                </nldd-container>
              </nldd-box>
              <nldd-container v-else gap="12">
                <nldd-activity-indicator
                  v-if="!b.inhoud && !klaar(i)"
                  size="24"
                  :text="
                    voortgang && voortgang.gelezen < voortgang.totaal
                      ? `Lijst doorlezen: ${voortgang.gelezen} van ${voortgang.totaal} rijen`
                      : 'Antwoord wordt gemaakt'
                  "
                  show-text
                ></nldd-activity-indicator>
                <AntwoordTekst :tekst="b.inhoud" />
                <nldd-container v-if="klaar(i) && geciteerd(b).length" gap="8">
                  <nldd-text size="sm" color="secondary">Rijen uit de lijst</nldd-text>
                  <nldd-list appearance="box-tinted" accessible-label="Rijen bij dit antwoord">
                    <nldd-list-item v-for="bron in geciteerd(b)" :key="bron.nummer" size="sm">
                      <nldd-list-item-segment button width="full" @click="emit('rij', bron)">
                        <nldd-text-cell width="fit-content" :text="`[${bron.nummer}]`" vertical-alignment="top"></nldd-text-cell>
                        <nldd-spacer-cell size="8"></nldd-spacer-cell>
                        <!-- Via het slot: anders leest de cel **…** uit een document als opmaak. -->
                        <nldd-text-cell>
                          {{ bron.naam }}
                          <span slot="supporting-text">{{ plek(bron) }}</span>
                        </nldd-text-cell>
                        <template v-if="!bron.citaatGevonden">
                          <nldd-spacer-cell size="8"></nldd-spacer-cell>
                          <nldd-cell><nldd-badge size="sm" color="warning" text="Citaat niet gevonden"></nldd-badge></nldd-cell>
                        </template>
                        <nldd-spacer-cell size="8"></nldd-spacer-cell>
                        <nldd-icon-cell size="20" color="secondary" icon="chevron-right"></nldd-icon-cell>
                      </nldd-list-item-segment>
                    </nldd-list-item>
                  </nldd-list>
                </nldd-container>
                <nldd-text v-if="b.dekking && klaar(i)" size="sm" color="secondary">{{ dekkingTekst(b.dekking) }}</nldd-text>
              </nldd-container>
            </template>
          </nldd-container>

          <nldd-container v-if="!actief && gesprekken.length" gap="8">
            <nldd-title size="5" heading-level="3" text="Eerdere gesprekken over deze lijst"></nldd-title>
            <nldd-list appearance="box-base" accessible-label="Eerdere gesprekken over deze lijst">
              <nldd-list-item v-for="g in gesprekken" :key="g.id">
                <nldd-list-item-segment button width="full" @click="openGesprek(g)">
                  <nldd-text-cell
                    :text="g.titel"
                    :supporting-text="datum(g.createdAt) + (gedeeld ? ` · gestart door ${g.eigen ? 'jij' : (g.ownerNaam ?? 'een collega')}` : '')"
                  ></nldd-text-cell>
                  <nldd-spacer-cell size="8"></nldd-spacer-cell>
                  <nldd-icon-cell size="20" color="secondary" icon="chevron-right"></nldd-icon-cell>
                </nldd-list-item-segment>
                <nldd-list-item-segment
                  v-if="magVerwijderen(g)"
                  button
                  :accessible-label="`${g.titel} verwijderen`"
                  @click="teVerwijderen = g"
                >
                  <nldd-icon-cell size="20" color="secondary" icon="trash"></nldd-icon-cell>
                </nldd-list-item-segment>
              </nldd-list-item>
            </nldd-list>
          </nldd-container>
        </nldd-container>

        <ChatInvoer
          slot="footer"
          :bezig="bezig"
          :vervolg="!!actief"
          :inzichten="null"
          placeholder="Stel een vraag over deze lijst…"
          uitleg="De antwoorden komen uit deze lijst, niet uit de hele documenten. Gemaakt door AI, kan fouten bevatten. Controleer de rijen."
          @verstuur="verstuur"
          @stop="controller?.abort()"
        />
      </nldd-page>
    </nldd-sheet>
  </Teleport>

  <Teleport to="body">
    <BevestigDialog
      :open="!!teVerwijderen"
      :text="`${teVerwijderen?.titel ?? 'Gesprek'} verwijderen?`"
      supporting-text="Het gesprek en alle vragen en antwoorden erin worden verwijderd. De lijst blijft staan."
      actie="Verwijder"
      @close="teVerwijderen = null"
      @bevestig="verwijder"
    />
  </Teleport>
</template>

<style scoped>
.vraag-tekst {
  white-space: pre-line;
}
</style>
