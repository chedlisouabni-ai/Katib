# Annotations de référence (gold)

Chaque fichier `*.json` décrit ce qu'une réunion **contient réellement** : décisions, actions
(propriétaire, destinataire, échéance), questions ouvertes, et attributions interdites.
`katib eval` traite la transcription (sans ASR) et compare le résultat à ces annotations.

* `transcripts/` : copies figées des transcriptions évaluées : la démo et deux
  enregistrements réels du même scénario synthétique (aucune donnée personnelle).
* Les réunions réelles (noms de personnes, sujets internes) sont annotées dans
  `eval/private/`, ignoré par git, et désignées par `"meeting": "<id>"` dans `data/meetings/`.
* `segment_ids` : segments où l'élément est dit ; une prédiction correspond si ses segments de
  preuve recoupent ceux-ci et si un mot-clé apparaît dans la citation ou le texte.
* `optional: true` : élément acceptable mais non exigé (ne compte ni en rappel ni en faux positif).
* `kinds` : types acceptés quand le classement décision/action est légitimement ambigu.
* `owner: null` : le propriétaire attendu est **inconnu** (aucun nom ne doit être inventé).
* `forbidden` : attributions qui ne doivent jamais apparaître (ex. le trésorier comme propriétaire).

Ces annotations ont été rédigées par Claude à partir des transcriptions, pendant la
reconstruction. **Elles doivent être relues par un humain** ; ajoutez vos propres réunions avec le
même format (copiez la transcription dans `transcripts/`).

La réunion du 30/11 en arabe (darija en écriture arabe) n'est pas annotée : sans traduction
vérifiée, une annotation serait inventée.
