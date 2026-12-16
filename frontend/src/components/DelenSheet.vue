<script setup lang="ts">
import { ref, watch } from 'vue';
import { api, type Kennisbank, type Lid } from '../api';
import BevestigDialog from './BevestigDialog.vue';

const props = defineProps<{ open: boolean; kennisbank: Kennisbank }>();
const emit = defineEmits<{ close: []; gewijzigd: [aantalLeden: number]; verlaten: [] }>();

const leden = ref<Lid[]>([]);
const laden = ref(false);
const email = ref('');
const emailOngeldig = ref(false);
const bezig = ref(false);
const fout = ref<string | null>(null);
const weghalen = ref<Lid | null>(null);
const verlatenOpen = ref(false);

async function laad() {
  laden.value = true;
  try {
    leden.value = await api.leden(props.kennisbank.id);
  } catch (e) {
    fout.value = (e as Error).message;
  } finally {
    laden.value = false;
  }
}

// De sheet blijft in de DOM; bij openen opnieuw laden en het formulier leegmaken.
watch(
  () => props.open,
  (open) => {
    if (!open) return;
    email.value = '';
    emailOngeldig.value = false;
    fout.value = null;
    laad();
  },
);

function waarde(e: Event): string {
  return (e as CustomEvent).detail?.value ?? (e.target as HTMLInputElement)?.value ?? '';
}

function aantalLeden() {
  return leden.value.filter((l) => !l.eigenaar).length;
}

async function deel() {
  const adres = email.value.trim();
  emailOngeldig.value = !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(adres);
  if (emailOngeldig.value) return;
  bezig.value = true;
  fout.value = null;
  try {
    leden.value.push(await api.deel(props.kennisbank.id, adres));
    email.value = '';
    emit('gewijzigd', aantalLeden());
  } catch (e) {
    fout.value = (e as Error).message;
  } finally {
    bezig.value = false;
  }
}

async function haalWeg() {
  const lid = weghalen.value;
  if (!lid) return;
  try {
    await api.verwijderLid(props.kennisbank.id, lid.sub);
    leden.value = leden.value.filter((l) => l.sub !== lid.sub);
    emit('gewijzigd', aantalLeden());
  } catch (e) {
    fout.value = (e as Error).message;
  }
}

async function verlaat() {
  const ik = leden.value.find((l) => l.zelf);
  if (!ik) return;
  try {
    await api.verwijderLid(props.kennisbank.id, ik.sub);
    emit('close');
    emit('verlaten');
  } catch (e) {
    fout.value = (e as Error).message;
  }
}

function naam(l: Lid) {
  const n = l.naam || l.email || 'Onbekende gebruiker';
  return l.zelf ? `${n} (jij)` : n;
}

function rol(l: Lid) {
  if (l.eigenaar) return 'Eigenaar';
  return l.naam && l.email ? `${l.email} · lid` : 'Lid';
}
</script>

<template>
  <nldd-sheet placement="right" width="480px" :open="open" @close="emit('close')">
    <nldd-page>
      <nldd-top-title-bar
        slot="header"
        text="Delen"
        dismiss-text="Sluit"
        collapse-anchor="delen-sheet-titel"
        @dismiss="emit('close')"
      ></nldd-top-title-bar>
      <nldd-simple-section>
        <nldd-container slot="header" gap="8">
          <nldd-title id="delen-sheet-titel" size="2" heading-level="1" :text="`${kennisbank.naam} delen`"></nldd-title>
          <nldd-text color="secondary">
            Iedereen hieronder ziet alle documenten en alle gesprekken in deze kennisbank, ook de
            gesprekken van vóór het delen. Leden kunnen documenten toevoegen en vragen stellen;
            wijzigen, documenten verwijderen en delen kan alleen de eigenaar.
          </nldd-text>
        </nldd-container>

        <nldd-container gap="24">
          <nldd-banner
            v-if="fout"
            variant="critical"
            text="Er ging iets mis"
            :supporting-text="fout"
            dismissible
            @dismiss="fout = null"
          ></nldd-banner>

          <nldd-form v-if="kennisbank.eigen" name="delen" @submit.prevent="deel">
            <nldd-form-field label="E-mailadres van een collega">
              <nldd-text-field
                name="email"
                type="email"
                :value="email"
                :invalid="emailOngeldig"
                maxlength="254"
                @input="email = waarde($event)"
                @keydown.enter.prevent="deel"
              ></nldd-text-field>
              <nldd-form-field-help-text v-if="emailOngeldig">Vul een geldig e-mailadres in.</nldd-form-field-help-text>
              <nldd-form-field-help-text v-else>De collega moet al een account voor FinKennis hebben.</nldd-form-field-help-text>
            </nldd-form-field>
            <nldd-form-actions>
              <nldd-button-group>
                <nldd-button appearance="primary" type="button" start-icon="person-badge-plus" text="Delen" :loading="bezig" @click="deel"></nldd-button>
              </nldd-button-group>
            </nldd-form-actions>
          </nldd-form>

          <nldd-container gap="8">
            <nldd-title size="5" heading-level="2" text="Wie heeft toegang"></nldd-title>
            <nldd-activity-indicator v-if="laden && !leden.length"></nldd-activity-indicator>
            <nldd-list v-else appearance="box-base" accessible-label="Wie heeft toegang">
              <nldd-list-item v-for="l in leden" :key="l.sub">
                <nldd-list-item-segment width="full">
                  <nldd-icon-cell :icon="l.eigenaar ? 'person-circle' : 'person'"></nldd-icon-cell>
                  <nldd-spacer-cell size="8"></nldd-spacer-cell>
                  <nldd-text-cell :text="naam(l)" :supporting-text="rol(l)"></nldd-text-cell>
                </nldd-list-item-segment>
                <nldd-list-item-segment
                  v-if="kennisbank.eigen && !l.eigenaar"
                  button
                  :accessible-label="`${naam(l)} weghalen`"
                  @click="weghalen = l"
                >
                  <nldd-icon-cell size="20" color="secondary" icon="person-badge-minus"></nldd-icon-cell>
                </nldd-list-item-segment>
              </nldd-list-item>
            </nldd-list>
          </nldd-container>

          <nldd-container v-if="!kennisbank.eigen">
            <nldd-button
              appearance="critical-tinted"
              start-icon="arrow-right-out-bucket"
              text="Kennisbank verlaten"
              @click="verlatenOpen = true"
            ></nldd-button>
          </nldd-container>
        </nldd-container>
      </nldd-simple-section>
    </nldd-page>
  </nldd-sheet>

  <BevestigDialog
    :open="!!weghalen"
    :text="`${weghalen ? naam(weghalen) : 'Lid'} weghalen?`"
    supporting-text="Deze collega ziet de kennisbank daarna niet meer. Gesprekken die hij of zij begon, blijven in de kennisbank staan."
    actie="Haal weg"
    @close="weghalen = null"
    @bevestig="haalWeg"
  />
  <BevestigDialog
    :open="verlatenOpen"
    :text="`${kennisbank.naam} verlaten?`"
    supporting-text="Je ziet de kennisbank, de documenten en de gesprekken daarna niet meer. De eigenaar kan hem opnieuw met je delen."
    actie="Verlaat"
    @close="verlatenOpen = false"
    @bevestig="verlaat"
  />
</template>
