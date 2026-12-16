<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { api, type Kennisbank, type Mij } from './api';
import { authEnabled, gebruikersnaam, logout } from './auth';
import Gebruikersbeheer from './components/Gebruikersbeheer.vue';
import KennisbankSheet from './components/KennisbankSheet.vue';
import KennisbankView from './components/KennisbankView.vue';

const kennisbanken = ref<Kennisbank[]>([]);
const geladen = ref(false);
const fout = ref<string | null>(null);
const sheetOpen = ref(false);
const ik = ref<Mij | null>(null);

// Eenvoudige hash-router: #/kennisbanken/<id> of #/gebruikers. Zo werken links, de terugknop
// en herladen.
const huidigId = ref<string | null>(null);
const beheerOpen = ref(false);
function leesHash() {
  const m = window.location.hash.match(/^#\/kennisbanken\/([0-9a-f-]+)/);
  huidigId.value = m ? m[1] : null;
  beheerOpen.value = window.location.hash === '#/gebruikers';
}
// Gebruikersbeheer loopt via de Keycloak Admin API, dus alleen met inloggen.
const magBeheren = computed(() => authEnabled && !!ik.value?.beheerder);
const accountNaam = computed(() => ik.value?.naam ?? gebruikersnaam() ?? 'Account');
const huidig = computed(() => kennisbanken.value.find((k) => k.id === huidigId.value) ?? null);

// Volgorde wijzigen: een navigatielijst kan in NLDD niet slepen (reorderable werkt alleen met
// type="list"), dus zolang deze modus aan staat, wordt de zijbalk een gewone lijst met
// sleepgrepen. Sleep met de muis of pak de greep en gebruik de pijltjestoetsen.
const ordenen = ref(false);
const volgordeFout = ref<string | null>(null);
let volgordeTimer: number | undefined;

function verplaats(e: Event) {
  const { fromIndex, toIndex } = (e as CustomEvent<{ fromIndex: number; toIndex: number }>).detail;
  const lijst = [...kennisbanken.value];
  const [kb] = lijst.splice(fromIndex, 1);
  lijst.splice(toIndex, 0, kb);
  kennisbanken.value = lijst;
  // Met de pijltjestoetsen komen er snel meerdere stappen achter elkaar: één keer bewaren.
  window.clearTimeout(volgordeTimer);
  volgordeTimer = window.setTimeout(bewaarVolgorde, 600);
}

async function bewaarVolgorde() {
  window.clearTimeout(volgordeTimer);
  volgordeTimer = undefined;
  try {
    await api.zetVolgorde(kennisbanken.value.map((k) => k.id));
    volgordeFout.value = null;
  } catch (e) {
    volgordeFout.value = (e as Error).message;
  }
}

function klaarMetOrdenen() {
  ordenen.value = false;
  if (volgordeTimer !== undefined) bewaarVolgorde();
}

async function laad() {
  try {
    kennisbanken.value = await api.kennisbanken();
    fout.value = null;
  } catch (e) {
    fout.value = (e as Error).message;
  } finally {
    geladen.value = true;
  }
}

function ondertitel(kb: Kennisbank) {
  const documenten = kb.aantalDocumenten === 1 ? '1 document' : `${kb.aantalDocumenten} documenten`;
  if (!kb.eigen) return `${documenten} · gedeeld door ${kb.ownerNaam ?? 'een collega'}`;
  return kb.aantalLeden ? `${documenten} · gedeeld` : documenten;
}

function aangemaakt(kb: Kennisbank) {
  kennisbanken.value.unshift(kb);
  window.location.hash = `#/kennisbanken/${kb.id}`;
}

function bijgewerkt(kb: Kennisbank) {
  const i = kennisbanken.value.findIndex((k) => k.id === kb.id);
  if (i >= 0) kennisbanken.value[i] = kb;
}

function naarLijst() {
  window.location.hash = '';
}

function verwijderd(id: string) {
  kennisbanken.value = kennisbanken.value.filter((k) => k.id !== id);
  naarLijst();
}

onMounted(() => {
  leesHash();
  window.addEventListener('hashchange', leesHash);
  laad();
  api
    .mij()
    .then((m) => (ik.value = m))
    .catch(() => (ik.value = null));
});
onUnmounted(() => {
  window.removeEventListener('hashchange', leesHash);
  if (volgordeTimer !== undefined) bewaarVolgorde();
});
</script>

<template>
  <nldd-skip-link text="Direct naar de inhoud"></nldd-skip-link>
  <nldd-shell>
    <nldd-bar-split-view>
      <!-- Bètamelding, gelijk aan de invulhulp: de NLDD-statusbalk hoort helemaal bovenaan en
           draagt één actie, dus de hele balk is de mailto-link. -->
      <nldd-split-view-pane slot="status">
        <nldd-status-bar
          variant="warning"
          text="Dit is een bètaversie van dit hulpmiddel. Vragen of feedback? innovatiemanagementfinancien@minfin.nl"
          href="mailto:innovatiemanagementfinancien@minfin.nl"
        ></nldd-status-bar>
      </nldd-split-view-pane>
      <nldd-split-view-pane slot="main">
        <nldd-navigation-split-view primary-sidebar-accessible-label="Kennisbanken">
          <nldd-split-view-pane slot="primary-sidebar" has-content background="tinted">
            <nldd-page accessible-label="Kennisbanken">
              <nldd-top-title-bar slot="header" text="FinKennis" heading-level="2">
                <nldd-icon-button
                  v-if="kennisbanken.length > 1 && !ordenen"
                  slot="toolbar"
                  icon="arrow-up-arrow-down"
                  text="Volgorde wijzigen"
                  @click="ordenen = true"
                ></nldd-icon-button>
                <nldd-icon-button
                  slot="toolbar"
                  icon="plus"
                  text="Nieuwe kennisbank"
                  @click="sheetOpen = true"
                ></nldd-icon-button>
                <nldd-icon-button
                  v-if="authEnabled"
                  slot="toolbar"
                  icon="person-circle"
                  :text="`Account: ${accountNaam}`"
                  expandable
                >
                  <nldd-menu slot="popup" accessible-label="Accountmenu">
                    <nldd-container slot="header" padding-inline="16" padding-block="12">
                      <nldd-identity
                        :text="accountNaam"
                        :supporting-text="ik?.email && ik.email !== accountNaam ? ik.email : ''"
                      ></nldd-identity>
                    </nldd-container>
                    <nldd-menu-item
                      v-if="magBeheren"
                      icon="person-2"
                      text="Gebruikersbeheer"
                      href="#/gebruikers"
                    ></nldd-menu-item>
                    <nldd-menu-item icon="arrow-right-out-bucket" text="Uitloggen" @select="logout()"></nldd-menu-item>
                  </nldd-menu>
                </nldd-icon-button>
              </nldd-top-title-bar>

              <nldd-simple-section>
                <nldd-banner v-if="fout" variant="critical" text="Kennisbanken laden mislukt" :supporting-text="fout">
                  <nldd-button slot="actions" text="Opnieuw proberen" @click="laad"></nldd-button>
                </nldd-banner>
                <nldd-activity-indicator v-else-if="!geladen"></nldd-activity-indicator>
                <nldd-container v-else-if="ordenen" gap="12">
                  <nldd-banner
                    v-if="volgordeFout"
                    variant="critical"
                    text="Volgorde bewaren mislukt"
                    :supporting-text="volgordeFout"
                  >
                    <nldd-button slot="actions" text="Opnieuw proberen" @click="bewaarVolgorde"></nldd-button>
                  </nldd-banner>
                  <nldd-list
                    reorderable
                    accessible-label="Volgorde van de kennisbanken"
                    @nldd-reorder="verplaats"
                  >
                    <nldd-list-item v-for="kb in kennisbanken" :key="kb.id">
                      <nldd-drag-handle-cell reorderable-only></nldd-drag-handle-cell>
                      <nldd-icon-cell :icon="kb.eigen && !kb.aantalLeden ? 'books-vertical' : 'person-2'"></nldd-icon-cell>
                      <nldd-spacer-cell size="8"></nldd-spacer-cell>
                      <nldd-text-cell :text="kb.naam" :supporting-text="ondertitel(kb)"></nldd-text-cell>
                    </nldd-list-item>
                  </nldd-list>
                  <nldd-button appearance="primary" text="Klaar" width="full" @click="klaarMetOrdenen"></nldd-button>
                </nldd-container>
                <nldd-list v-else type="navigation" accessible-label="Kennisbanken">
                  <nldd-list-item
                    v-for="kb in kennisbanken"
                    :key="kb.id"
                    :href="`#/kennisbanken/${kb.id}`"
                    :current="kb.id === huidigId"
                  >
                    <nldd-icon-cell :icon="kb.eigen && !kb.aantalLeden ? 'books-vertical' : 'person-2'"></nldd-icon-cell>
                    <nldd-spacer-cell size="8"></nldd-spacer-cell>
                    <nldd-text-cell :text="kb.naam" :supporting-text="ondertitel(kb)"></nldd-text-cell>
                  </nldd-list-item>
                  <nldd-inline-dialog
                    slot="empty"
                    icon="books-vertical"
                    text="Nog geen kennisbanken"
                    supporting-text="Maak een kennisbank en voeg documenten toe om er vragen over te stellen."
                  >
                    <nldd-button
                      slot="actions"
                      appearance="primary"
                      start-icon="plus"
                      text="Nieuwe kennisbank"
                      @click="sheetOpen = true"
                    ></nldd-button>
                  </nldd-inline-dialog>
                </nldd-list>
              </nldd-simple-section>
            </nldd-page>
          </nldd-split-view-pane>

          <!-- Als property binden (camelCase): een kebab-case binding zet het attribuut ook bij false. -->
          <nldd-split-view-pane slot="main" :hasContent="!!huidig || (beheerOpen && magBeheren)">
            <Gebruikersbeheer v-if="beheerOpen && magBeheren" @terug="naarLijst" />
            <KennisbankView
              v-else-if="huidig"
              :key="huidig.id"
              :kennisbank="huidig"
              :mijn-naam="ik?.naam ?? ik?.email ?? null"
              @bijgewerkt="bijgewerkt"
              @verwijderd="verwijderd"
              @terug="naarLijst"
            />
            <nldd-page v-else landmarks="page" accessible-label="Inhoud">
              <nldd-simple-section grow vertical-alignment="center">
                <nldd-inline-dialog
                  icon="message-rectangle-text"
                  text="Kies een kennisbank"
                  supporting-text="Kies links een kennisbank om documenten te beheren of er vragen over te stellen."
                ></nldd-inline-dialog>
              </nldd-simple-section>
            </nldd-page>
          </nldd-split-view-pane>
        </nldd-navigation-split-view>
      </nldd-split-view-pane>
    </nldd-bar-split-view>
  </nldd-shell>

  <Teleport to="body">
    <KennisbankSheet :open="sheetOpen" @close="sheetOpen = false" @opgeslagen="aangemaakt" />
  </Teleport>
</template>
