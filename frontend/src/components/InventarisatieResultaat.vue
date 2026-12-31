<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { api, type InventarisatieDetail, type InventarisatieRij, type Kennisbank, type RijBron, type Vermelding } from '../api';
import { downloadCsv } from '../csv';
import InventarisatieChat from './InventarisatieChat.vue';

const props = defineProps<{ kennisbank: Kennisbank; id: string; mijnNaam: string | null }>();
const emit = defineEmits<{ terug: [] }>();

const inv = ref<InventarisatieDetail | null>(null);
const fout = ref<string | null>(null);
const bezig = ref(false);
const gekozen = ref<InventarisatieRij | null>(null);
// De chat over de lijst staat in een sheet over de tabel; de tabel blijft erachter staan.
const chatOpen = ref(false);
// De rij die een klik op een rijnummer in de chat heeft aangewezen; blijft gemarkeerd tot de
// volgende klik, zodat je hem ook terugvindt nadat je de sheet hebt gesloten.
const gemarkeerd = ref<number | null>(null);
let timer: number | undefined;
let weg = false;

async function laad() {
  window.clearTimeout(timer);
  try {
    inv.value = await api.inventarisatie(props.kennisbank.id, props.id);
    fout.value = null;
  } catch (e) {
    fout.value = (e as Error).message;
  }
  // Ook na een mislukte aanroep doorgaan: de inventarisatie loopt op de server gewoon verder.
  if (!weg && inv.value?.status === 'verwerken') timer = window.setTimeout(laad, 5000);
}

// Een klik op een rijnummer in de chat: scroll naar de rij en markeer hem, in plaats van een
// sheet met bronnen te openen. Is de lijst intussen opnieuw samengevoegd, dan kan een nummer
// een andere rij zijn; daarom ook op naam zoeken.
function toonRij(bron: RijBron) {
  const rijen = inv.value?.rijen ?? [];
  const opNummer = rijen[bron.nummer - 1];
  const index = opNummer?.waarden[0] === bron.naam ? bron.nummer - 1 : rijen.findIndex((r) => r.waarden[0] === bron.naam);
  if (index < 0) {
    fout.value = `“${bron.naam}” staat niet meer in de lijst.`;
    return;
  }
  gemarkeerd.value = index + 1;
  document.getElementById(`rij-${index + 1}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' });
}

async function opnieuw() {
  bezig.value = true;
  try {
    await api.leesMislukteOpnieuw(props.kennisbank.id, props.id);
    await laad();
  } catch (e) {
    fout.value = (e as Error).message;
  } finally {
    bezig.value = false;
  }
}

const mislukt = computed(() => inv.value?.documenten.filter((d) => d.status === 'fout') ?? []);
const gevonden = computed(() => inv.value?.documenten.reduce((n, d) => n + d.aantalVermeldingen, 0) ?? 0);
const nietGecontroleerd = computed(
  () => inv.value?.rijen.filter((r) => !r.vermeldingen.some((v) => v.citaatGevonden)).length ?? 0,
);

function documenten(r: InventarisatieRij) {
  return [...new Set(r.vermeldingen.map((v) => v.bestandsnaam))];
}

function plek(v: Vermelding) {
  return v.pagina ? `${v.bestandsnaam}, pagina ${v.pagina}` : v.bestandsnaam;
}

const kolombreedtes = computed(
  () =>
    `56px minmax(200px, 2fr) 170px ${'minmax(130px, 1fr) '.repeat((inv.value?.kolommen.length ?? 1) - 1)}`,
);

function gecontroleerd(v: Vermelding) {
  return v.citaatGevonden ? 'ja' : 'nee';
}

function downloadLijst() {
  const i = inv.value;
  if (!i) return;
  downloadCsv(i.titel, [
    ['NR', ...i.kolommen.map((k) => k.naam), 'AANTAL DOCUMENTEN', 'DOCUMENTEN', 'CITAAT', 'CITAAT GEVONDEN IN DOCUMENT'],
    ...i.rijen.map((r, n) => {
      const docs = documenten(r);
      const v = r.vermeldingen.find((x) => x.citaatGevonden) ?? r.vermeldingen[0];
      return [`${n + 1}`, ...r.waarden, `${docs.length}`, docs.join(' | '), v.citaat, gecontroleerd(v)];
    }),
  ]);
}

function downloadVermeldingen() {
  const i = inv.value;
  if (!i) return;
  downloadCsv(`${i.titel} - alle vermeldingen`, [
    ['NR', ...i.kolommen.map((k) => k.naam), 'DOCUMENTTITEL', 'PAGINA', 'CITAAT', 'CITAAT GEVONDEN IN DOCUMENT'],
    ...i.rijen.flatMap((r, n) =>
      r.vermeldingen.map((v) => [
        `${n + 1}`,
        ...v.waarden,
        v.bestandsnaam,
        v.pagina ? `${v.pagina}` : '',
        v.citaat,
        gecontroleerd(v),
      ]),
    ),
  ]);
}

onMounted(laad);
onUnmounted(() => {
  weg = true;
  window.clearTimeout(timer);
});
</script>

<template>
  <nldd-container gap="24">
    <nldd-container layout="wrap" gap="8">
      <nldd-button appearance="secondary" text="Alle inventarisaties" @click="emit('terug')"></nldd-button>
      <template v-if="inv?.status === 'gereed' && inv.rijen.length">
        <nldd-button
          appearance="primary"
          start-icon="message-rectangle-text"
          text="Stel een vraag over deze lijst"
          @click="chatOpen = true"
        ></nldd-button>
        <nldd-button appearance="secondary" start-icon="download" text="Download lijst (CSV)" @click="downloadLijst"></nldd-button>
        <nldd-button appearance="secondary" start-icon="download" text="Download alle vermeldingen (CSV)" @click="downloadVermeldingen"></nldd-button>
      </template>
    </nldd-container>

    <nldd-banner v-if="fout" variant="critical" text="Er ging iets mis" :supporting-text="fout"></nldd-banner>
    <nldd-activity-indicator v-if="!inv && !fout" size="24" text="Inventarisatie laden" show-text></nldd-activity-indicator>

    <template v-if="inv">
      <nldd-title size="4" heading-level="2" :text="inv.titel" :supporting-text="inv.zoekopdracht"></nldd-title>

      <nldd-progress-bar
        v-if="inv.status === 'verwerken'"
        :text="
          inv.documentenGelezen + inv.documentenMislukt < inv.documentenTotaal
            ? `Documenten worden gelezen. Tot nu toe ${gevonden} vermeldingen gevonden.`
            : 'Dubbele vermeldingen worden samengevoegd.'
        "
        :max="inv.documentenTotaal"
        :value="inv.documentenGelezen + inv.documentenMislukt"
        :value-text="`${inv.documentenGelezen} van ${inv.documentenTotaal} documenten gelezen`"
      ></nldd-progress-bar>
      <!-- De dekking komt uit de database, niet van het taalmodel. -->
      <nldd-banner
        v-else
        :variant="mislukt.length ? 'warning' : 'success'"
        :text="`${inv.documentenGelezen} van ${inv.documentenTotaal} documenten helemaal gelezen`"
        :supporting-text="`${inv.rijen.length} unieke rijen uit ${gevonden} vermeldingen. Het taalmodel kan iets missen of verkeerd samenvoegen; controleer belangrijke rijen in het document.`"
      ></nldd-banner>

      <nldd-banner v-if="inv.foutmelding" variant="warning" text="Niet alles is samengevoegd" :supporting-text="inv.foutmelding"></nldd-banner>
      <nldd-banner
        v-if="nietGecontroleerd"
        variant="warning"
        :text="nietGecontroleerd === 1 ? 'Van 1 rij is het citaat niet gevonden' : `Van ${nietGecontroleerd} rijen is het citaat niet gevonden`"
        supporting-text="Het citaat staat niet letterlijk in het document. Controleer deze rijen zelf; ze zijn gemarkeerd in de lijst."
      ></nldd-banner>

      <!-- De sheet staat los van de tabel: heen en weer gaan breekt het gesprek niet af. -->
      <InventarisatieChat
        v-if="inv.status === 'gereed' && inv.rijen.length"
        :kennisbank="kennisbank"
        :inventarisatie="inv"
        :mijn-naam="mijnNaam"
        :open="chatOpen"
        @close="chatOpen = false"
        @rij="toonRij"
      />
      <nldd-table
        v-if="inv.status === 'gereed'"
        :accessible-label="inv.titel"
        :columns="kolombreedtes"
      >
        <nldd-table-row slot="header">
          <nldd-text-cell text="Nr"></nldd-text-cell>
          <!-- De bronnen naast de naam: bij veel kolommen vallen de laatste buiten beeld. -->
          <nldd-text-cell :text="inv.kolommen[0].naam"></nldd-text-cell>
          <nldd-text-cell text="Bronnen"></nldd-text-cell>
          <nldd-text-cell v-for="k in inv.kolommen.slice(1)" :key="k.naam" :text="k.naam"></nldd-text-cell>
        </nldd-table-row>
        <nldd-table-row v-for="(r, n) in inv.rijen" :key="n" :id="`rij-${n + 1}`" :selected="gemarkeerd === n + 1">
          <nldd-text-cell vertical-alignment="top">{{ n + 1 }}</nldd-text-cell>
          <!-- Via het slot, niet via text: anders leest de cel **…** uit een document als opmaak. -->
          <nldd-text-cell vertical-alignment="top">{{ r.waarden[0] }}</nldd-text-cell>
          <nldd-cell vertical-alignment="top">
            <nldd-container gap="4">
              <nldd-button
                size="sm"
                appearance="neutral-tinted"
                :text="documenten(r).length === 1 ? '1 document' : `${documenten(r).length} documenten`"
                :accessible-label="`Bronnen van ${r.waarden[0]} bekijken`"
                @click="gekozen = r"
              ></nldd-button>
              <nldd-badge
                v-if="!r.vermeldingen.some((v) => v.citaatGevonden)"
                size="sm"
                color="warning"
                text="Citaat niet gevonden"
              ></nldd-badge>
            </nldd-container>
          </nldd-cell>
          <nldd-text-cell v-for="(w, k) in r.waarden.slice(1)" :key="k" vertical-alignment="top">{{ w }}</nldd-text-cell>
        </nldd-table-row>
        <nldd-inline-dialog
          slot="empty"
          icon="checklist"
          text="Niets gevonden"
          supporting-text="In de gelezen documenten staat niets dat bij de zoekopdracht past."
        ></nldd-inline-dialog>
      </nldd-table>

      <nldd-container v-if="mislukt.length" gap="8">
        <nldd-title size="5" heading-level="3" text="Niet gelezen documenten"></nldd-title>
        <nldd-list appearance="box-base" accessible-label="Niet gelezen documenten">
          <nldd-list-item v-for="d in mislukt" :key="d.id">
            <nldd-text-cell :text="d.bestandsnaam" :supporting-text="d.foutmelding ?? undefined"></nldd-text-cell>
          </nldd-list-item>
        </nldd-list>
        <nldd-container v-if="inv.status === 'gereed'" layout="row">
          <nldd-button appearance="secondary" start-icon="refresh" text="Lees deze documenten opnieuw" :loading="bezig" @click="opnieuw"></nldd-button>
        </nldd-container>
      </nldd-container>
    </template>
  </nldd-container>

  <Teleport to="body">
    <nldd-sheet placement="right" width="560px" :open="!!gekozen" @close="gekozen = null">
      <nldd-page>
        <nldd-top-title-bar
          slot="header"
          text="Bronnen"
          dismiss-text="Sluit"
          collapse-anchor="vermeldingen-titel"
          @dismiss="gekozen = null"
        ></nldd-top-title-bar>
        <nldd-simple-section>
          <nldd-title id="vermeldingen-titel" slot="header" size="2" heading-level="1" :text="gekozen?.waarden[0] ?? 'Bronnen'"></nldd-title>
          <nldd-list appearance="box-base" accessible-label="Vermeldingen">
            <nldd-list-item v-for="(v, n) in gekozen?.vermeldingen ?? []" :key="n">
              <nldd-text-cell>
                <span slot="overline">{{ plek(v) }}</span>
                “{{ v.citaat }}”
                <span slot="supporting-text">{{ v.waarden.map((w, k) => `${inv?.kolommen[k]?.naam}: ${w}`).join(' · ') }}</span>
              </nldd-text-cell>
              <template v-if="!v.citaatGevonden">
                <nldd-spacer-cell size="8"></nldd-spacer-cell>
                <nldd-cell vertical-alignment="top">
                  <nldd-badge size="sm" color="warning" text="Citaat niet gevonden"></nldd-badge>
                </nldd-cell>
              </template>
            </nldd-list-item>
          </nldd-list>
        </nldd-simple-section>
      </nldd-page>
    </nldd-sheet>
  </Teleport>
</template>
