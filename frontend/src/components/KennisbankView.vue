<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';
import { api, type InzichtenStatus, type Kennisbank } from '../api';
import BevestigDialog from './BevestigDialog.vue';
import ChatInvoer from './ChatInvoer.vue';
import ChatTab from './ChatTab.vue';
import DelenSheet from './DelenSheet.vue';
import DocumentenTab from './DocumentenTab.vue';
import InventarisatiesTab from './InventarisatiesTab.vue';
import KennisbankSheet from './KennisbankSheet.vue';

// mijnNaam: hoe mijn eigen vragen in een gedeeld gesprek heten, tot het gesprek opnieuw laadt.
const props = defineProps<{ kennisbank: Kennisbank; mijnNaam: string | null }>();
const emit = defineEmits<{ bijgewerkt: [kb: Kennisbank]; verwijderd: [id: string]; terug: [] }>();

type Tab = 'chat' | 'inventarisaties' | 'documenten';
const tab = ref<Tab>(props.kennisbank.aantalDocumenten ? 'chat' : 'documenten');
// De vraag uit de chat, als iemand daar een inventarisatie van wil maken.
const teInventariseren = ref('');
const sheetOpen = ref(false);
const delenOpen = ref(false);
const verwijderOpen = ref(false);
const chat = ref<InstanceType<typeof ChatTab> | null>(null);

// nldd-page 0.13.0 zet in root-scrollmodus (smal scherm, één kolom) de sticky footer zijn eigen
// hoogte boven de onderrand. Daarom alleen een sticky invoerveld als de pagina zelf scrolt;
// op smal staat het veld gewoon onder het gesprek. De pagina meldt de modus in data-scroll.
const pagina = ref<HTMLElement | null>(null);
const rootScroll = ref(false);
let observer: MutationObserver | undefined;
onMounted(() => {
  const el = pagina.value;
  if (!el) return;
  const lees = () => (rootScroll.value = el.dataset.scroll === 'root');
  observer = new MutationObserver(lees);
  observer.observe(el, { attributes: true, attributeFilter: ['data-scroll'] });
  lees();
});
onUnmounted(() => observer?.disconnect());

// Hoe ver de inzichten zijn, voor de chat: zolang er nog documenten onderweg zijn, elke tien
// seconden bijwerken.
const inzichten = ref<InzichtenStatus | null>(null);
let inzichtenTimer: number | undefined;
async function laadInzichten() {
  window.clearTimeout(inzichtenTimer);
  try {
    inzichten.value = await api.inzichtenStatus(props.kennisbank.id);
  } catch {
    // Niet erg: de chat werkt ook zonder; volgende keer opnieuw.
  }
  if (inzichten.value?.documentenOnderweg) inzichtenTimer = window.setTimeout(laadInzichten, 10000);
}
onMounted(laadInzichten);
onUnmounted(() => window.clearTimeout(inzichtenTimer));
watch(() => props.kennisbank.id, laadInzichten);
watch(tab, laadInzichten);

function kiesTab(e: Event) {
  const item = (e as CustomEvent).detail?.item as HTMLElement | undefined;
  teInventariseren.value = '';
  tab.value = (item?.dataset.tab as Tab | undefined) ?? 'chat';
}

function inventariseer(vraag: string) {
  teInventariseren.value = vraag;
  tab.value = 'inventarisaties';
}

async function verwijder() {
  await api.verwijderKennisbank(props.kennisbank.id);
  emit('verwijderd', props.kennisbank.id);
}

function documentenGewijzigd(aantal: number) {
  // Nieuwe uploads krijgen straks ook inzichten; de status meteen bijwerken.
  laadInzichten();
  if (aantal !== props.kennisbank.aantalDocumenten) {
    emit('bijgewerkt', { ...props.kennisbank, aantalDocumenten: aantal });
  }
}
</script>

<template>
  <nldd-page
    ref="pagina"
    landmarks="page"
    :accessible-label="kennisbank.naam"
    sticky-header
    :stickyFooter="tab === 'chat' && !rootScroll"
  >
    <nldd-top-title-bar
      slot="header"
      :text="kennisbank.naam"
      back-text="Kennisbanken"
      collapse-anchor="kennisbank-titel"
      @back="emit('terug')"
    >
      <nldd-icon-button
        slot="toolbar"
        :icon="kennisbank.eigen ? 'share' : 'person-2'"
        :text="kennisbank.eigen ? 'Kennisbank delen' : 'Gedeeld met jou: wie heeft toegang'"
        @click="delenOpen = true"
      ></nldd-icon-button>
      <nldd-icon-button
        v-if="kennisbank.eigen"
        slot="toolbar"
        icon="pencil"
        text="Kennisbank bewerken"
        @click="sheetOpen = true"
      ></nldd-icon-button>
      <nldd-icon-button
        v-if="kennisbank.eigen"
        slot="toolbar"
        icon="trash"
        text="Kennisbank verwijderen"
        @click="verwijderOpen = true"
      ></nldd-icon-button>
    </nldd-top-title-bar>

    <nldd-simple-section grow>
      <nldd-container slot="header" gap="16">
        <nldd-title
          id="kennisbank-titel"
          size="2"
          heading-level="1"
          :text="kennisbank.naam"
          :supporting-text="kennisbank.omschrijving || undefined"
        ></nldd-title>
        <nldd-container v-if="!kennisbank.eigen || kennisbank.aantalLeden" layout="row">
          <nldd-tag
            size="sm"
            color="accent"
            icon="person-2"
            :text="
              kennisbank.eigen
                ? `Gedeeld met ${kennisbank.aantalLeden === 1 ? '1 collega' : `${kennisbank.aantalLeden} collega's`}`
                : `Gedeeld door ${kennisbank.ownerNaam ?? 'een collega'}`
            "
          ></nldd-tag>
        </nldd-container>
        <nldd-tab-bar accessible-label="Onderdelen" @select="kiesTab">
          <nldd-tab-bar-item data-tab="chat" icon="message-rectangle-text" text="Chat" :current="tab === 'chat'"></nldd-tab-bar-item>
          <nldd-tab-bar-item
            data-tab="inventarisaties"
            icon="checklist"
            text="Inventarisaties"
            :current="tab === 'inventarisaties'"
          ></nldd-tab-bar-item>
          <nldd-tab-bar-item
            data-tab="documenten"
            icon="documents"
            text="Documenten"
            :current="tab === 'documenten'"
          ></nldd-tab-bar-item>
        </nldd-tab-bar>
      </nldd-container>

      <ChatTab
        v-if="tab === 'chat'"
        ref="chat"
        :kennisbank="kennisbank"
        :inzichten="inzichten"
        :mijn-naam="mijnNaam"
        @naar-documenten="tab = 'documenten'"
        @inventariseer="inventariseer"
      />
      <InventarisatiesTab
        v-else-if="tab === 'inventarisaties'"
        :kennisbank="kennisbank"
        :begin-vraag="teInventariseren"
        :mijn-naam="mijnNaam"
      />
      <DocumentenTab v-else :kennisbank="kennisbank" @gewijzigd="documentenGewijzigd" />
    </nldd-simple-section>

    <ChatInvoer
      v-if="tab === 'chat'"
      slot="footer"
      :bezig="chat?.bezig ?? false"
      :vervolg="!!chat?.actief"
      :inzichten="inzichten"
      @verstuur="(vraag) => chat?.verstuur(vraag)"
      @stop="chat?.stop()"
    />
  </nldd-page>

  <Teleport to="body">
    <KennisbankSheet
      :open="sheetOpen"
      :kennisbank="kennisbank"
      @close="sheetOpen = false"
      @opgeslagen="emit('bijgewerkt', { ...$event, aantalDocumenten: kennisbank.aantalDocumenten })"
    />
    <DelenSheet
      :open="delenOpen"
      :kennisbank="kennisbank"
      @close="delenOpen = false"
      @gewijzigd="(aantalLeden) => emit('bijgewerkt', { ...kennisbank, aantalLeden })"
      @verlaten="emit('verwijderd', kennisbank.id)"
    />
    <BevestigDialog
      :open="verwijderOpen"
      :text="`${kennisbank.naam} verwijderen?`"
      supporting-text="De kennisbank, alle documenten en alle gesprekken worden verwijderd, ook voor de collega's met wie je hem deelt. Dit kun je niet ongedaan maken."
      actie="Verwijder"
      @close="verwijderOpen = false"
      @bevestig="verwijder"
    />
  </Teleport>
</template>
