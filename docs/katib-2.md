# Katib 2 — rapport de reconstruction (19 décembre 2026)

Ce document distingue trois états : **implémenté** (le code existe), **testé ici** (exécuté
dans l'environnement de développement, sans GPU, sans Ollama, sans Kokoro, sans réseau vers
Hugging Face) et **à valider sur le laptop** (RTX 5050, Debian 13). Rien de ce qui est marqué
« à valider » n'a été exécuté ici.

## 1. Résumé

Katib 2 reconstruit le pipeline Python complet (`src/katib/`, 29 modules) autour d'une règle :
un brouillon peut oublier quelque chose, mais ne doit jamais l'inventer. Chaque décision,
action et question cite une phrase que le code retrouve dans la transcription ; l'horodatage
vient du segment qui contient la citation ; le responsable, le destinataire et l'échéance sont
vérifiés contre la phrase. L'interface React existante est conservée (même design), branchée
sur la nouvelle API, traduite en français, avec un circuit de relecture (corriger, retirer,
marquer comme relu) et les exports. Les 47 réunions existantes sont lues sans modification ;
la première fois que Katib 2 réécrit un fichier d'une réunion v1, l'original est copié dans
`v1/` du dossier de la réunion.

Les fichiers Python d'origine remplacés sont dans `katib-original-backup/` (à côté de `katib/`),
avec l'ancienne interface construite et les anciens tests.

## 2. Arborescence

Voir « Repo layout » dans le README. Nouveaux dossiers : `eval/gold/` (annotations + transcriptions
figées), `eval/private/` (réunions réelles, ignoré par git), `src/katib/demo_data/` (script et
transcription de la démo, pour une installation neuve), `schemas/llm/` (sorties attendues du modèle).

## 3. Décisions techniques

| Sujet | Décision | Pourquoi |
|---|---|---|
| Citations | recherche exacte puis approchée (SequenceMatcher ≥ 0,82) sur des jetons normalisés (accents, nombres en lettres en/fr → chiffres, mots darija entiers) ; le texte affiché est le texte verbatim | le modèle reformule légèrement ; on ne garde que ce qui est réellement dit |
| Horodatage | calculé à partir du segment (et des mots) qui contiennent la citation | les identifiants de segment donnés par le modèle sont souvent faux |
| Responsables | règles explicites : sujet nommé, demande adressée (« Sami, can you… », vocatif « Great, Sami. Can you… »), première personne → locuteur, pronom seulement s'il n'y a qu'un candidat, « to me » → locuteur ; sinon **inconnu** | erreurs de l'ancienne version (le trésorier propriétaire) |
| Étiquettes de voix | « Pers B : Yes, I'll book… » qui répond à « Sami, can you book… » fusionne en une action de Sami, confiance haute | réunions réelles avec séparation des voix |
| Échéances | uniquement à partir des mots de la citation ; année déduite de la date de réunion | pas d'échéance inventée |
| Rappel | règles (candidats) + modèle ; un engagement fort oublié par le modèle est rajouté (`added_by_rules`) sauf si le modèle l'a explicitement écarté (`candidate_review: none`) ; une citation inventée ne « couvre » pas un candidat | une action ne doit pas disparaître |
| Stabilité | température 0, seed 42, top_k 1, sortie JSON imposée par schéma, une relance avec les erreurs, déduplication déterministe | même entrée → même sortie |
| Résumé / brief | le modèle n'écrit que le résumé et les sujets ; les chiffres et noms absents des notes sont refusés (repli déterministe) | pas de chiffre inventé |
| Langues | langue par segment (Whisper + lexique) ; darija latine jamais classée « ar » ; darija en écriture arabe translittérée (original conservé) | réunions réelles en code-switching |
| Réseau | Whisper chargé avec `local_files_only` et `HF_HUB_OFFLINE=1` ; l'URL Ollama doit être locale | « aucun appel réseau pendant le traitement » |
| GPU | une étape GPU à la fois : Ollama déchargé avant Whisper, Whisper libéré avant le modèle ; bibliothèques CUDA pip préchargées | 8 Go de VRAM ; ancienne erreur `libcublas.so.12` |
| Stockage | SQLite WAL (index, segments, tâches) + fichiers par réunion ; migration de l'ancienne table ; corbeille `data/trash/` | rien n'est perdu, tout reste lisible |
| Q&R | BM25 (k1 1,5, b 0,75) + voisins de la même réunion + petit dictionnaire fr/en/darija ; refus explicite sous un seuil ; réponse du modèle refusée si elle cite des segments ou chiffres absents | réponses toujours justifiées |
| Interface | design d'origine conservé ; progression par WebSocket (repli en interrogation) ; sous-titres en direct par WebSocket | demandé : ne pas remplacer inutilement |
| Compte rendu automatique | case « Rédiger le compte rendu automatiquement » (activée par défaut) | le README v1 disait « jamais automatique », la mission décrit un pipeline complet : l'utilisateur choisit |
| `make clean` | ne supprime plus `data/` | l'ancienne cible effaçait toutes les réunions |

## 4. Fonctionnalités

| Fonction | Implémenté | Testé ici | À valider sur le laptop |
|---|---|---|---|
| Conversion audio (WAV, MP3, M4A, OGG, FLAC, WEBM → 16 kHz mono) | oui | oui (ffmpeg embarqué) | — |
| Transcription faster-whisper large-v3-turbo, langue par segment | oui | avec un faux modèle Whisper | **vraie transcription, GPU** |
| Séparation des voix (Pers A/B…) | oui | signaux synthétiques ; mesuré plus tôt sur 3 enregistrements réels | sur de nouvelles réunions |
| Extraction (règles) + vérification + attribution | oui | oui, 6 réunions annotées | — |
| Extraction par Qwen 2.5 7B (Ollama) | oui | avec un faux Ollama (sorties scriptées) | **qualité réelle, temps, stabilité** |
| Compte rendu JSON/Markdown validé par schéma | oui | oui | rédaction par Qwen |
| Résumé audio Kokoro (en, fr) | oui | absence de Kokoro (repli texte) | **synthèse réelle** |
| Q&R BM25 + citations + refus | oui | oui (faux Ollama pour la réponse rédigée) | avec Qwen |
| Exports md, txt, WhatsApp, json, docx, pdf, ogg | oui | oui | — |
| API FastAPI, tâches, WebSocket (progression, direct) | oui | oui (TestClient) | — |
| Interface React (français) | oui | build Vite + parcours Chrome sans écran, 0 erreur console | micro du navigateur |
| Sous-titres en direct | oui | faux décodeur | **latence réelle avec Whisper** |
| Évaluation (`katib eval`) | oui | mode règles | **mode llm, --runs 3** |
| Démo (`katib demo --fast`) | oui | oui, installation neuve | `katib demo` complet (Whisper) |
| Lecture des 47 réunions v1 | oui | copie de `data/` : 47 indexées, 0 fichier modifié | — |

## 5. Tests réellement exécutés ici

* `pytest` : **107 tests réussis** en ~5 s, dans le venv de travail **et** dans une
  installation neuve faite depuis `katib/` (`uv pip install -e '.[ui,export,dev]'`). Domaines :
  config, audio, schémas et prompts, ASR simulé, découpage, extraction (règles et faux modèle),
  vérification des citations, recalcul des horodatages, responsables/destinataires,
  déduplication, absence d'Ollama, absence de Kokoro, BM25, réponses citées, refus, API
  FastAPI (dont WebSocket direct et progression), persistance SQLite, migration v1,
  conservation des fichiers v1, exports, sous-titres, voix. Tests de régression : « Nour… send
  it to me » (jamais le trésorier), « I'll ask the treasurer » (engagement du locuteur),
  horodatage jamais emprunté à un autre segment, action jamais perdue en déduplication ou
  cachée par une citation inventée, darija latine jamais classée arabe.
* `katib eval --mode rules` sur 6 réunions annotées (démo, 2 enregistrements réels du scénario,
  3 réunions réelles privées) : décisions rappel 88 % / précision 100 % (7/8), actions 100 % /
  100 % (12/12), questions 100 % / 100 % (3/3), responsable 100 %, destinataire 100 %,
  échéance 100 %, écart d'horodatage 0 s, ancrage 100 %, 0 attribution interdite. Seul oubli :
  « we're gonna sue him » (3arka), engagement collectif que les règles ne gardent pas.
  **Attention** : ces annotations ont été écrites par Claude d'après les transcriptions ; elles
  doivent être relues. Le mode règles a été affiné sur ces mêmes réunions : ce score n'est pas
  une mesure sur des données nouvelles.
* Parcours de l'interface dans Chrome sans écran sur une copie des 47 réunions : démo,
  synthèse, transcription, questions, compte rendu, correction d'une action, bibliothèque,
  ouverture d'une réunion v1. Aucune erreur JavaScript.
* Empreintes SHA-1 des 334 fichiers de `data/meetings` et `data/demo` identiques avant et après
  (réindexation et livraison).

Non exécuté ici (impossible dans cet environnement) : Whisper réel (Hugging Face bloqué),
GPU/CUDA, Ollama et Qwen, Kokoro, micro réel.

**Support Windows (ajouté le 19 décembre 2026)** : 147 tests réussis sous Linux, dont 40 dans
`tests/test_windows.py` qui simulent Windows ou vérifient que Linux ne change pas (chargement des DLL CUDA depuis `nvidia\*\bin`, choix float16 quand la carte
refuse int8, commandes affichées avec `.venv\Scripts\`, console en UTF-8, fichier verrouillé
par un antivirus, polices Windows pour le PDF, `config.toml` avec BOM, encodage et fins de
ligne des scripts `.ps1` et `.cmd`). **Rien n'a été exécuté sur un vrai Windows** : ni les
scripts PowerShell, ni l'installation, ni le GPU sous Windows. L'exécution de PowerShell n'a
pas été possible dans cet environnement ; seule une vérification statique a été faite
(accolades équilibrées, pas de syntaxe propre à PowerShell 7).

## 6. Problèmes connus

* La darija reste mal reconnue par Whisper (pas d'étiquette tunisienne) : Katib la garde en
  lettres latines mais ne peut pas corriger ce que Whisper a mal entendu.
* Sans modèle (mode règles), le résumé et le brief sont des phrases fixes qui citent les
  citations dans leur langue d'origine ; c'est lisible mais peu élégant.
* Kokoro n'a pas de voix arabe : brief en texte seulement pour un compte rendu en arabe.
* La séparation des voix est approximative (MFCC) ; elle peut fusionner deux voix proches.
* Les prompts v2 n'ont jamais été exécutés par Qwen : le format JSON est imposé, mais la
  qualité d'extraction réelle reste à mesurer (`katib eval --mode llm --runs 3`).

## 7. Installation sur Debian 13 (sans sudo)

```bash
cd ~/Milky-Pers/Milky-Proj/katib
bash scripts/bootstrap.sh          # uv, .venv 3.12, dépendances (+ CUDA si GPU), Whisper, Kokoro, Ollama, interface
.venv/bin/katib doctor --gpu-probe
.venv/bin/katib demo --fast
.venv/bin/katib ui --open          # http://127.0.0.1:7860
```

Node.js 20+ est nécessaire pour construire l'interface (`bash scripts/build_web.sh`).
Le fichier `web/package-lock.json` pointe désormais vers le registre officiel npm
(`registry.npmjs.org`) ; pour un miroir : `KATIB_NPM_REGISTRY=<url> bash scripts/build_web.sh`.

## 7b. Installation sous Windows 10/11 (sans droits administrateur)

1. Double-cliquer sur `windows-install.cmd` (une fois) : uv, `.venv` Python 3.12,
   dépendances, cuBLAS/cuDNN si `nvidia-smi` répond, Whisper, Kokoro, Ollama pour
   l'utilisateur (winget ou installateur officiel), puis `katib doctor`.
2. Double-cliquer sur `windows-start.cmd` à chaque utilisation : Ollama puis
   http://127.0.0.1:7860.

En PowerShell : `.\.venv\Scripts\katib doctor --gpu-probe`, `.\.venv\Scripts\katib demo --fast`,
et `powershell -ExecutionPolicy Bypass -File tasks.ps1 test` (équivalent du Makefile).
L'interface est fournie déjà construite ; Node.js ne sert qu'à modifier `web\`.

## 8. Activer et vérifier le GPU

```bash
nvidia-smi                                                     # le pilote voit la RTX 5050
.tools/uv/uv pip install --python .venv/bin/python -e '.[gpu]' # ou : uv pip install … si uv est global
.venv/bin/katib doctor --gpu-probe                             # attendu : ✓ Whisper sur GPU  cuda (int8_float16)
KATIB_ASR_DEVICE=cuda .venv/bin/katib transcribe data/demo/fake_meeting.wav
```

Sous Windows : `nvidia-smi` dans PowerShell, puis `.\.venv\Scripts\katib doctor --gpu-probe`.
Les DLL viennent de `.venv\Lib\site-packages\nvidia\*\bin` ; Katib les ajoute lui-même au
chemin de recherche des DLL.

Avec `compute_type = "auto"`, Katib demande à CTranslate2 ce que la carte accepte
(int8_float16, sinon float16 : CTranslate2 désactive int8 sur certaines cartes RTX 50),
réessaie en float16, puis seulement passe au CPU.
Si la sonde échoue, Katib transcrit sur CPU (int8) et l'écrit dans les remarques de la réunion.

## 9. Validation finale avec Ollama, Qwen 7B et Kokoro

```bash
bash scripts/start_ollama.sh                        # serveur local + qwen2.5:7b-instruct
.venv/bin/katib doctor                              # Ollama ✓, modèle ✓, Kokoro ✓, Whisper local ✓
make test                                           # 147 tests (Windows : tasks.ps1 test)
.venv/bin/katib demo                                # chemin complet : Whisper → Qwen → Kokoro
.venv/bin/katib eval --mode llm --runs 3            # rappel, précision, responsables, stabilité
.venv/bin/katib process <votre_reunion.m4a> --title "Bureau" --diarize --output-language fr
.venv/bin/katib ui --open                           # relecture : corriger, retirer, marquer comme relu, exporter
```

Points à vérifier : aucune attribution interdite et stabilité 100 % dans le rapport
`eval/results/<date>-llm.json` ; le trésorier n'apparaît jamais comme responsable dans la démo ;
le brief audio dure 60 à 90 s ; une réunion de 30 min se traite en moins de 10 min sur GPU ;
couper le Wi-Fi ne change rien au traitement.
