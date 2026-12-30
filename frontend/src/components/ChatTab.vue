<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue';
import { api, stelVraag, type Bericht, type Dekking, type Gesprek, type InzichtenStatus, type Kennisbank, type Voortgang } from '../api';
import AntwoordTekst from './AntwoordTekst.vue';
import BevestigDialog from './BevestigDialog.vue';
import DekkingSheet from './DekkingSheet.vue';
import InzichtenVoortgang from './InzichtenVoortgang.vue';

const props = defineProps<{ kennisbank: Kennisbank; inzichten: InzichtenStatus | null; mijnNaam: string | null }>();

// In een gedeelde kennisbank zien alle leden alle gesprekken; dan staat erbij wie wat vroeg.
const gedeeld = computed(() => !props.kennisbank.eigen || props.kennisbank.aantalLeden > 0);
// Een gesprek verwijdert wie het begon, of de eigenaar van de kennisbank.
function magVerwijderen(g: Gesprek) {
  return g.eigen || props.kennisbank.eigen;
}

// Er is één manier van vragen. Deze voorbeelden maken zichtbaar dat je ook kunt vragen wat er
// opvalt over de documenten heen (daarvoor zijn de inzichten), niet alleen naar feiten.
const SUGGESTIES = [
  'Wat valt op over de documenten heen?',
  "Welke risico's komen in meer documenten terug?",
  'Waar spreken de documenten elkaar tegen?',
];
const emit = defineEmits<{ naarDocumenten: []; inventariseer: [vraag: string] }>();

const gesprekken = ref<Gesprek[]>([]);
const actief = ref<Gesprek | null>(null);
const berichten = ref<Bericht[]>([]);
const bezig = ref(false);
// Bij een vraag over alle documenten: hoe ver het lezen is.
const voortgang = ref<Voortgang | null>(null);
const fout = ref<string | null>(null);
// Vraagt iemand om een volledige lijst, dan stelt de chat een inventarisatie voor.
const voorstel = ref<string | null>(null);
const teVerwijderen = ref<Gesprek | null>(null);
// Het antwoord waarvan de bekeken documenten open staan.
const dekkingVan = ref<Bericht | null>(null);
let controller: AbortController | null = null;

async function laadGesprekken() {
  try {
    gesprekken.value = await api.gesprekken(props.kennisbank.id);
  } catch (e) {
    fout.value = (e as Error).message;
  }
}

async function open(g: Gesprek) {
  fout.value = null;
  voorstel.value = null;
  const detail = await api.gesprek(g.id);
  actief.value = detail;
  berichten.value = detail.berichten;
  scrollNaarEinde();
}

function nieuw() {
  stop();
  actief.value = null;
  berichten.value = [];
  fout.value = null;
  voorstel.value = null;
  laadGesprekken();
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

// Niet dit component scrolt maar de nldd-page eromheen. scrollIntoView zou het einde onder de
// sticky invoerbalk leggen; daarom de scroller van de pagina zelf helemaal naar beneden.
type Pagina = HTMLElement & { scrollTarget?: HTMLElement; scrollEventTarget?: EventTarget };
const wortel = ref<HTMLElement | null>(null);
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

// Meescrollen met het antwoord tot de gebruiker zelf omhoog scrolt; wie weer helemaal
// onderaan komt, volgt weer. Een drempel ("dicht bij de bodem") werkt niet: een kleine
// scrollstap omhoog valt binnen de drempel en het volgende token trekt je terug.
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

// In smalle schermen scrolt het document in plaats van de pagina; daarom bij elke vraag
// opnieuw koppelen aan wat de pagina op dat moment als scroller opgeeft.
let gekoppeld: EventTarget | null = null;
function koppelScroll() {
  const doel = pagina()?.scrollEventTarget ?? null;
  if (doel === gekoppeld) return;
  gekoppeld?.removeEventListener('scroll', opScroll);
  doel?.addEventListener('scroll', opScroll, { passive: true });
  gekoppeld = doel;
}

async function verstuur(vraag: string) {
  if (bezig.value) return;
  fout.value = null;
  voortgang.value = null;
  voorstel.value = null;
  bezig.value = true;
  controller = new AbortController();
  try {
    if (!actief.value) {
      actief.value = await api.maakGesprek(props.kennisbank.id);
    }
    const nu = new Date().toISOString();
    berichten.value.push({
      id: `v-${nu}`,
      rol: 'user',
      auteurNaam: props.mijnNaam,
      modus: 'chat',
      inhoud: vraag,
      bronnen: [],
      dekking: null,
      createdAt: nu,
    });
    berichten.value.push({
      id: `a-${nu}`,
      rol: 'assistant',
      auteurNaam: null,
      modus: 'chat',
      inhoud: '',
      bronnen: [],
      dekking: null,
      createdAt: nu,
    });
    // Via de reactieve array muteren, zodat Vue elke token ziet.
    const antwoord = berichten.value[berichten.value.length - 1];
    koppelScroll();
    volg = true;
    scrollNaarEinde();

    await stelVraag(
      actief.value.id,
      vraag,
      {
        bronnen: (b) => (antwoord.bronnen = b),
        dekking: (d) => (antwoord.dekking = d),
        voortgang: (v) => (voortgang.value = v),
        inventarisatie: (v) => (voorstel.value = v),
        token: (t) => {
          antwoord.inhoud += t;
          if (volg) scrollNaarEinde();
        },
      },
      controller.signal,
    );
  } catch (e) {
    if ((e as Error).name !== 'AbortError') fout.value = (e as Error).message;
  } finally {
    bezig.value = false;
    controller = null;
  }
}

function stop() {
  controller?.abort();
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
defineExpose({ actief, bezig, verstuur, stop });

// Alleen de bronnen waar het antwoord echt naar verwijst, zoals [2] of [1][3].
function geciteerd(b: Bericht) {
  const nummers = new Set([...b.inhoud.matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1])));
  return b.bronnen.filter((bron) => nummers.has(bron.nummer));
}

// De aantallen komen uit de database, niet van het taalmodel.
function dekkingTekst(d: Dekking) {
  const totaal = d.bekeken.length + d.mislukt.length + d.overgeslagen.length + d.nietVerwerkt.length;
  const delen = [`Stukken uit ${d.bekeken.length} van ${totaal} documenten bekeken`];
  if (d.mislukt.length) delen.push(`${d.mislukt.length} mislukt`);
  if (d.nietVerwerkt.length) delen.push(`${d.nietVerwerkt.length} niet doorzoekbaar`);
  return delen.join(' · ');
}

function datum(iso: string) {
  return new Date(iso).toLocaleString('nl-NL', { dateStyle: 'medium', timeStyle: 'short' });
}

function gesprekInfo(g: Gesprek) {
  if (!gedeeld.value) return datum(g.createdAt);
  const wie = g.eigen ? 'jij' : (g.ownerNaam ?? 'een collega');
  return `${datum(g.createdAt)} · gestart door ${wie}`;
}
</script>

<template>
  <nldd-container ref="wortel" gap="24">
    <nldd-container layout="row" gap="8">
      <nldd-button
        v-if="actief"
        appearance="secondary"
        start-icon="plus"
        text="Nieuw gesprek"
        @click="nieuw"
      ></nldd-button>
      <nldd-button
        v-if="actief && magVerwijderen(actief)"
        appearance="secondary"
        start-icon="trash"
        text="Verwijder gesprek"
        :disabled="bezig"
        @click="teVerwijderen = actief"
      ></nldd-button>
    </nldd-container>

    <nldd-banner v-if="fout" variant="critical" text="Er ging iets mis" :supporting-text="fout" dismissible @dismiss="fout = null"></nldd-banner>

    <!-- Geen actief gesprek: uitleg en eerdere gesprekken -->
    <template v-if="!actief">
      <nldd-inline-dialog
        v-if="kennisbank.aantalDocumenten === 0"
        icon="upload-document"
        text="Deze kennisbank is nog leeg"
        supporting-text="Voeg eerst documenten toe. Daarna kun je er vragen over stellen."
      >
        <nldd-button slot="actions" appearance="primary" text="Documenten toevoegen" @click="emit('naarDocumenten')"></nldd-button>
      </nldd-inline-dialog>
      <!-- Uitleg, voorbeeldvragen en voortgang als één blok: de voorbeelden hangen af van de
           inzichten, dus de voortgang hoort erbij. Niet in het slot van de inline-dialog: die
           houdt zijn inhoud smal, dan komen de voorbeelden onder elkaar te staan. -->
      <nldd-container v-else gap="16" horizontal-alignment="center">
        <nldd-inline-dialog
          icon="sparkles"
          text="Stel een vraag over de documenten"
          supporting-text="Vraag naar feiten, of naar wat opvalt, zoals risico's en tegenstrijdigheden. Elk antwoord noemt de bronnen."
        ></nldd-inline-dialog>
        <nldd-container max-width="760px">
          <nldd-banner
            variant="accent"
            size="sm"
            text="De chat bekijkt niet alle documenten"
            supporting-text="Je krijgt snel antwoord uit de stukken die het best bij je vraag passen. Wil je zeker weten dat elk document helemaal gelezen wordt, bijvoorbeeld voor een volledige lijst? Maak dan een inventarisatie."
          >
            <nldd-button
              slot="actions"
              size="sm"
              appearance="secondary"
              text="Naar inventarisaties"
              @click="emit('inventariseer', '')"
            ></nldd-button>
          </nldd-banner>
        </nldd-container>
        <nldd-container gap="16" max-width="760px">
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
          <InzichtenVoortgang :status="inzichten" />
        </nldd-container>
      </nldd-container>

      <nldd-container v-if="gesprekken.length" gap="8">
        <nldd-title size="5" heading-level="2" text="Eerdere gesprekken"></nldd-title>
        <nldd-list appearance="box-base" accessible-label="Eerdere gesprekken">
          <!-- Twee acties per rij (openen en verwijderen), dus segmenten in plaats van een
               rij die zelf een knop is. -->
          <nldd-list-item v-for="g in gesprekken" :key="g.id">
            <nldd-list-item-segment button width="full" @click="open(g)">
              <nldd-icon-cell icon="message-rectangle-text"></nldd-icon-cell>
              <nldd-spacer-cell size="8"></nldd-spacer-cell>
              <nldd-text-cell :text="g.titel" :supporting-text="gesprekInfo(g)"></nldd-text-cell>
              <nldd-spacer-cell size="12"></nldd-spacer-cell>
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
    </template>

    <!-- Het gesprek -->
    <nldd-container v-else gap="24" role="log" aria-live="polite" aria-label="Gesprek">
      <template v-for="(b, i) in berichten" :key="b.id">
        <!-- NLDD-containers hebben size containment en krimpen niet tot hun tekst; daarom een
             vraag als blok over de volle breedte. -->
        <nldd-box v-if="b.rol === 'user'" background="accent-tinted">
          <nldd-container padding="12" gap="8">
            <nldd-text v-if="gedeeld && b.auteurNaam" size="sm" color="secondary">{{ b.auteurNaam }}</nldd-text>
            <nldd-tag v-if="b.modus === 'inzichten'" size="sm" color="accent" icon="sparkles" text="Inzichten"></nldd-tag>
            <span class="vraag-tekst">{{ b.inhoud }}</span>
          </nldd-container>
        </nldd-box>
        <nldd-container v-else gap="12">
          <nldd-activity-indicator
            v-if="!b.inhoud && bezig"
            size="24"
:text="
              voortgang && voortgang.gelezen < voortgang.totaal
                ? `Documenten doorlezen: ${voortgang.gelezen} van ${voortgang.totaal}`
                : 'Antwoord wordt gemaakt'
            "
            show-text
          ></nldd-activity-indicator>
          <AntwoordTekst :tekst="b.inhoud" />
          <nldd-container v-if="!(bezig && i === berichten.length - 1) && geciteerd(b).length" gap="8">
            <nldd-text size="sm" color="secondary">Bronnen</nldd-text>
            <nldd-list appearance="box-tinted" accessible-label="Bronnen bij dit antwoord">
              <nldd-list-item v-for="bron in geciteerd(b)" :key="bron.nummer" size="sm">
                <nldd-text-cell width="fit-content" :text="`[${bron.nummer}]`" vertical-alignment="top"></nldd-text-cell>
                <nldd-spacer-cell size="8"></nldd-spacer-cell>
                <nldd-text-cell
                  :text="bron.bestandsnaam + (bron.pagina ? `, pagina ${bron.pagina}` : '') + (bron.kopjes.length ? ` — ${bron.kopjes.join(' › ')}` : '')"
                  :supporting-text="bron.fragment.length >= 400 ? bron.fragment + '…' : bron.fragment"
                ></nldd-text-cell>
              </nldd-list-item>
            </nldd-list>
          </nldd-container>
          <nldd-container v-if="b.dekking && !(bezig && i === berichten.length - 1)" layout="wrap" gap="8" vertical-alignment="center">
            <nldd-text size="sm" color="secondary">{{ dekkingTekst(b.dekking) }}</nldd-text>
            <nldd-button size="sm" appearance="neutral-tinted" text="Welke documenten?" @click="dekkingVan = b"></nldd-button>
            <!-- Bij een brede vraag verwacht je alles; dan de weg naar een inventarisatie erbij. -->
            <nldd-button
              v-if="b.dekking.alleDocumenten && b.dekking.overgeslagen.length"
              size="sm"
              appearance="neutral-tinted"
              text="Alle documenten lezen? Maak een inventarisatie"
              @click="emit('inventariseer', berichten[i - 1]?.inhoud ?? '')"
            ></nldd-button>
          </nldd-container>
        </nldd-container>
      </template>
      <nldd-banner
        v-if="voorstel"
        variant="warning"
        text="De chat geeft geen volledige lijst"
        supporting-text="Hij bekijkt alleen de stukken die het best bij je vraag passen. Een inventarisatie leest elk document helemaal en laat zien welke documenten gelezen zijn."
      >
        <nldd-button
          slot="actions"
          appearance="primary"
          text="Maak een inventarisatie"
          @click="emit('inventariseer', voorstel)"
        ></nldd-button>
      </nldd-banner>
    </nldd-container>
  </nldd-container>

  <Teleport to="body">
    <DekkingSheet
      :open="!!dekkingVan"
      :dekking="dekkingVan?.dekking ?? null"
      :geciteerd="dekkingVan ? geciteerd(dekkingVan) : []"
      @close="dekkingVan = null"
    />
    <BevestigDialog
      :open="!!teVerwijderen"
      :text="`${teVerwijderen?.titel ?? 'Gesprek'} verwijderen?`"
      supporting-text="Het gesprek en alle vragen en antwoorden erin worden verwijderd. Dit kun je niet ongedaan maken."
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
