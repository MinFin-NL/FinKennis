<script setup lang="ts">
import { computed } from 'vue';
import type { Bron, Dekking } from '../api';

// geciteerd: de bronnen waar het antwoord naar verwijst.
const props = defineProps<{ open: boolean; dekking: Dekking | null; geciteerd: Bron[] }>();
const emit = defineEmits<{ close: [] }>();

const groepen = computed(() => {
  const d = props.dekking;
  if (!d) return [];
  // Op document, niet op naam: twee documenten kunnen hetzelfde heten.
  const genoemd = new Map(props.geciteerd.map((b) => [b.documentId, b.bestandsnaam]));
  return [
    { titel: 'In het antwoord genoemd', namen: [...genoemd.values()].sort((a, b) => a.localeCompare(b, 'nl')) },
    { titel: 'Bekeken', namen: d.bekeken },
    { titel: 'Lezen mislukt', namen: d.mislukt },
    { titel: 'Niet bekeken', namen: d.overgeslagen },
    { titel: 'Niet doorzoekbaar (verwerken niet klaar of mislukt)', namen: d.nietVerwerkt },
  ].filter((g) => g.namen.length);
});
</script>

<template>
  <nldd-sheet placement="right" width="560px" :open="open" @close="emit('close')">
    <nldd-page>
      <nldd-top-title-bar
        slot="header"
        text="Welke documenten?"
        dismiss-text="Sluit"
        collapse-anchor="dekking-titel"
        @dismiss="emit('close')"
      ></nldd-top-title-bar>
      <nldd-simple-section>
        <nldd-title id="dekking-titel" slot="header" size="2" heading-level="1" text="Welke documenten?"></nldd-title>
        <nldd-container gap="24">
          <nldd-text color="secondary">
            Van een bekeken document zag de assistent alleen de stukken die het best bij de vraag
            passen, niet de hele tekst. Een inventarisatie leest wel elk document helemaal.
          </nldd-text>
          <nldd-container v-for="g in groepen" :key="g.titel" gap="8">
            <nldd-title size="5" heading-level="2" :text="`${g.titel} (${g.namen.length})`"></nldd-title>
            <nldd-list appearance="box-base" :accessible-label="g.titel">
              <nldd-list-item v-for="(naam, n) in g.namen" :key="n" size="sm">
                <nldd-text-cell>{{ naam }}</nldd-text-cell>
              </nldd-list-item>
            </nldd-list>
          </nldd-container>
        </nldd-container>
      </nldd-simple-section>
    </nldd-page>
  </nldd-sheet>
</template>
