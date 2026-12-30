<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue';
import { api, type Inventarisatie, type Kennisbank } from '../api';
import BevestigDialog from './BevestigDialog.vue';
import InventarisatieResultaat from './InventarisatieResultaat.vue';

// beginVraag: wat iemand in de chat vroeg; staat klaar om aan te passen en te starten.
const props = defineProps<{ kennisbank: Kennisbank; beginVraag: string; mijnNaam: string | null }>();

const inventarisaties = ref<Inventarisatie[]>([]);
const actief = ref<string | null>(null);
const vraag = ref(props.beginVraag);
const veldKey = ref(0);
const bezig = ref(false);
const fout = ref<string | null>(null);
const teVerwijderen = ref<Inventarisatie | null>(null);
let timer: number | undefined;
let weg = false;

async function laad() {
  window.clearTimeout(timer);
  try {
    inventarisaties.value = await api.inventarisaties(props.kennisbank.id);
  } catch (e) {
    fout.value = (e as Error).message;
  }
  if (!weg && inventarisaties.value.some((i) => i.status === 'verwerken')) {
    timer = window.setTimeout(laad, 5000);
  }
}

function waarde(e: Event): string {
  return (e as CustomEvent).detail?.value ?? (e.target as HTMLTextAreaElement)?.value ?? '';
}

async function start() {
  const tekst = vraag.value.trim();
  if (!tekst || bezig.value) return;
  bezig.value = true;
  fout.value = null;
  try {
    const inv = await api.maakInventarisatie(props.kennisbank.id, tekst);
    vraag.value = '';
    veldKey.value++;
    actief.value = inv.id;
    await laad();
  } catch (e) {
    fout.value = (e as Error).message;
  } finally {
    bezig.value = false;
  }
}

async function verwijder() {
  const inv = teVerwijderen.value;
  if (!inv) return;
  try {
    await api.verwijderInventarisatie(props.kennisbank.id, inv.id);
    await laad();
  } catch (e) {
    fout.value = (e as Error).message;
  }
}

function terug() {
  actief.value = null;
  laad();
}

function info(i: Inventarisatie) {
  const datum = new Date(i.createdAt).toLocaleString('nl-NL', { dateStyle: 'medium', timeStyle: 'short' });
  const mislukt = i.documentenMislukt ? `, ${i.documentenMislukt} niet gelezen` : '';
  return `${datum} · ${i.documentenGelezen} van ${i.documentenTotaal} documenten gelezen${mislukt}`;
}

onMounted(laad);
onUnmounted(() => {
  weg = true;
  window.clearTimeout(timer);
});
</script>

<template>
  <InventarisatieResultaat v-if="actief" :key="actief" :kennisbank="kennisbank" :id="actief" :mijn-naam="mijnNaam" @terug="terug" />
  <nldd-container v-else gap="24">
    <nldd-banner v-if="fout" variant="critical" text="Er ging iets mis" :supporting-text="fout" dismissible @dismiss="fout = null"></nldd-banner>

    <nldd-box>
      <nldd-container padding="16" gap="16">
        <nldd-form-field label="Wat wil je verzamelen uit alle documenten?">
          <nldd-multi-line-text-field
            :key="veldKey"
            :value="vraag"
            rows="4"
            maxlength="4000"
            placeholder="Bijvoorbeeld: alle rapportages en dashboards die genoemd worden, met naam, type, frequentie, opsteller en ontvanger"
            @input="vraag = waarde($event)"
          ></nldd-multi-line-text-field>
          <nldd-form-field-help-text>
            Noem de kolommen die je wilt. De documenttitel, de pagina en een citaat komen er vanzelf bij.
          </nldd-form-field-help-text>
        </nldd-form-field>
        <nldd-text size="sm" color="secondary">
          Elk document wordt helemaal gelezen. Bij veel documenten duurt dat lang; je kunt intussen
          verder werken of de pagina sluiten.
        </nldd-text>
        <nldd-container layout="row">
          <nldd-button appearance="primary" text="Start inventarisatie" :loading="bezig" @click="start"></nldd-button>
        </nldd-container>
      </nldd-container>
    </nldd-box>

    <nldd-list appearance="box-base" accessible-label="Inventarisaties">
      <nldd-list-item v-for="i in inventarisaties" :key="i.id">
        <nldd-list-item-segment button width="full" @click="actief = i.id">
          <nldd-text-cell :text="i.titel" :supporting-text="info(i)"></nldd-text-cell>
          <nldd-spacer-cell size="8"></nldd-spacer-cell>
          <nldd-cell>
            <nldd-badge
              size="sm"
              :color="i.status === 'gereed' ? (i.documentenMislukt ? 'warning' : 'success') : 'accent'"
              :text="i.status === 'gereed' ? (i.documentenMislukt ? 'Klaar, niet volledig' : 'Klaar') : 'Loopt'"
            ></nldd-badge>
          </nldd-cell>
          <nldd-spacer-cell size="8"></nldd-spacer-cell>
          <nldd-icon-cell size="20" color="secondary" icon="chevron-right"></nldd-icon-cell>
        </nldd-list-item-segment>
        <nldd-list-item-segment
          v-if="i.eigen || kennisbank.eigen"
          button
          :accessible-label="`${i.titel} verwijderen`"
          @click="teVerwijderen = i"
        >
          <nldd-icon-cell size="20" color="secondary" icon="trash"></nldd-icon-cell>
        </nldd-list-item-segment>
      </nldd-list-item>
      <nldd-inline-dialog
        slot="empty"
        icon="checklist"
        text="Nog geen inventarisaties"
        supporting-text="Gebruik een inventarisatie als je alles van een soort uit alle documenten wilt, zoals alle rapportages of alle toezeggingen."
      ></nldd-inline-dialog>
    </nldd-list>
  </nldd-container>

  <Teleport to="body">
    <BevestigDialog
      :open="!!teVerwijderen"
      :text="`${teVerwijderen?.titel ?? 'Inventarisatie'} verwijderen?`"
      supporting-text="De lijst en de gesprekken erover worden verwijderd. Loopt de inventarisatie nog, dan stopt het lezen. Dit kun je niet ongedaan maken."
      actie="Verwijder"
      @close="teVerwijderen = null"
      @bevestig="verwijder"
    />
  </Teleport>
</template>
