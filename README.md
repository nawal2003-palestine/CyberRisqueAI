# CyberRisk AI

**Plateforme d'aide à l'évaluation des risques de cybersécurité, à la gouvernance et à l'audit documentaire.**  
*Local AI-assisted cybersecurity risk assessment, with evidence tracking and human review.*

Projet académique — ENSA Tanger · Cybersécurité et Cyber Intelligence.

[![Backend tests](https://github.com/nawal2003-palestine/CyberRisqueAI/actions/workflows/tests.yml/badge.svg)](https://github.com/nawal2003-palestine/CyberRisqueAI/actions/workflows/tests.yml)

## Présentation

CyberRisk AI transforme un dossier documentaire en propositions structurées de faits, d'actifs, de risques et de mesures de traitement. Le projet s'appuie sur une démarche inspirée d'ISO/IEC 27005:2022 et sur les références de contrôles de l'Annexe A d'ISO/IEC 27001:2022. Le modèle de langage est exécuté localement via Ollama ; les calculs de cotation sont réalisés par Python et les décisions restent sous la responsabilité de l'analyste.

> **Statut : prototype fonctionnel en cours de validation.** Les résultats générés constituent des propositions, non des constats d'audit certifiés. L'utilisation de données réelles exige une recette métier et sécurité préalable.

## Fonctionnalités

- Import de documents PDF et DOCX ; contrôle préalable de leur lisibilité et OCR facultatif.
- Extraction des faits, rattachement aux passages sources, requalification et dédoublonnage.
- Reconstitution du contexte, inventaire des actifs et identification des informations manquantes.
- Proposition de scénarios de risque et cotation paramétrable (vraisemblance × impact).
- Proposition de traitements et de références de contrôles ISO/IEC 27001, avec estimation du risque résiduel.
- Revue humaine, commentaires, validation ou rejet, traçabilité des décisions.
- Matrices de risques et tableau de bord initial/résiduel.
- Génération de livrables PDF, Word et Excel ; contrôle des exports nécessaire avant diffusion.
- Exécution directe du pipeline ou orchestration facultative avec n8n.

## Architecture

```mermaid
flowchart TD
    D[Documents PDF / DOCX] --> B[Backend FastAPI]
    C[Critères YAML et instructions] --> B
    U[Interface Streamlit] <--> B
    B --> E[Lecture et extraction]
    E --> L[Ollama : modèle local]
    L --> F[Faits, actifs et risques proposés]
    F --> R[Contrôles Python et cotation]
    R --> V[Revue et validation humaine]
    V --> X[Rapports PDF, Word et Excel]
    B <--> S[Stockage des évaluations]
    N[n8n : facultatif] --> B
```

| Composant | Technologie |
| --- | --- |
| Interface | Streamlit |
| API | FastAPI, Pydantic |
| IA locale | Ollama, Qwen2.5 |
| Traitement des documents | Python, extraction PDF/DOCX, Tesseract facultatif |
| Stockage | SQLAlchemy, configuration locale / PostgreSQL selon le déploiement |
| Orchestration | n8n (facultatif) |
| Qualité | pytest, GitHub Actions |

## Démarrage rapide — Windows

Les commandes suivantes correspondent à l'archive Windows du projet avec les lanceurs `start_windows.bat` et `stop_windows.bat`.

**Prérequis :** Windows 10/11, Python 3.12 recommandé (le lanceur tente également Python 3.11), Ollama, espace disque disponible. Docker et n8n ne sont pas nécessaires pour le test local.

1. Depuis GitHub, cliquer sur **Code → Download ZIP**, extraire le ZIP et ouvrir PowerShell dans le dossier extrait. Entrer ensuite dans le sous-dossier contenant les lanceurs :

   ```powershell
   cd .\CyberRisk_AI
   ```
2. Vérifier qu'Ollama est installé et que le modèle est disponible :

   ```powershell
   ollama list
   ```

   Si `qwen2.5:3b` n'apparaît pas, télécharger uniquement ce modèle :

   ```powershell
   ollama pull qwen2.5:3b
   ```

3. Lancer la plateforme :

   ```powershell
   .\start_windows.bat
   ```

   Lors du premier lancement, suivre les instructions de configuration et choisir un mot de passe solide. Conserver le terminal ouvert.

4. Ouvrir [l'interface locale](http://127.0.0.1:8501). Vérifier **System status** : backend disponible, Ollama accessible, modèle présent.

| Service | Adresse locale de cette archive |
| --- | --- |
| Interface | http://127.0.0.1:8501 |
| Documentation API | http://127.0.0.1:8000/docs |
| Ollama | http://127.0.0.1:11434 |
| n8n (optionnel) | http://127.0.0.1:5678 |

Arrêt des services du projet (uniquement si les ports 8000, 8501 et 5678 ne sont utilisés par aucune autre application ; sinon fermer les fenêtres propres au projet) :

```powershell
.\stop_windows.bat
```

Éviter deux analyses IA simultanées sur un même ordinateur peu puissant. Si un port est occupé, identifier le service concerné avant de l'arrêter.

## Parcours d'une évaluation

1. **New assessment** : créer une évaluation et importer un document fictif.
2. Vérifier **Part A** (configuration YAML) et **Part B** (instructions de l'analyste).
3. Démarrer l'analyse et suivre les étapes dans **Assessments**.
4. Examiner **Evidence**, **Assets**, **Risks** et **Treatments**.
5. Vérifier chaque citation dans le document, corriger les cotations et décider des validations. La génération de nouveaux exports exige la fin des huit étapes et le calcul des scores initiaux et résiduels.
6. Consulter **Dashboard** et **Audit**, puis générer les livrables depuis **Reports**.
7. Comparer les données exportées avec les données validées de l'interface avant diffusion.

## Organisation du dépôt

```text
CyberRisqueAI/
├── .github/workflows/   Intégration continue
├── .gitignore          Exclusion des secrets et données privées
├── README.md
└── CyberRisk_AI/
    ├── backend/             API, pipeline, moteur de cotation et tests
    ├── frontend/            Interface Streamlit
    ├── config/              Critères d'évaluation et instructions
    ├── n8n/                 Workflows d'orchestration
    ├── scripts/             Outils d'évaluation et maintenance
    ├── docs/                Documentation et rapport du projet
    ├── data/                Stockage local (données sensibles à exclure)
    ├── .env.example        Modèle de configuration sans secrets
    ├── start_windows.bat
    └── stop_windows.bat
```

### Configuration

- `config/assessment_config.yaml` : échelles, niveaux, critères d'acceptation et paramètres.
- `config/analyst_instructions.md` : instructions d'analyse.
- `config/catalogues/iso27001_2022_annex_a.json` : catalogue de références de contrôles.

Les paramètres de chaque évaluation doivent être adaptés au périmètre et aux critères de l'organisation.

### Tests

Depuis le sous-dossier `CyberRisk_AI`, après installation des dépendances :

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

Résultat de la vérification locale sous Python 3.12 : **44 tests réussis** (deux avertissements de dépréciation des dépendances). La suite automatisée utilise une IA factice ; elle ne remplace pas une évaluation réelle du modèle local. Le workflow `.github/workflows/tests.yml` permet d'intégrer les tests au dépôt GitHub. Le cas Atlas et son attendu sont disponibles dans `backend/tests/fixtures/`.

## Résultats expérimentaux

Les résultats historiques présentés dans le rapport concernent des cas fictifs et différentes révisions.

| Cas | Observation |
| --- | --- |
| Atlas MicroFinance | 7 risques attendus sur 8 couverts dans l'essai final ; revue humaine requise. |
| Veyrane Industrie (16 pages) | Dépassement de fenêtre de contexte identifié ; découpage et reprise par étape étudiés. Analyse complète non confirmée. |
| Kasba Market (3 pages) | 28 faits, 7 risques proposés, 10 appels IA ; 6 231,2 secondes cumulées d'appels, soit environ 1 h 44. Aucun risque validé lors de la capture. |

Les durées dépendent du modèle, du matériel et du volume documentaire. Le temps cumulé des appels n'est pas une mesure de la durée complète. Les écarts de rattachement des preuves et de cohérence des exports observés sur Kasba doivent être traités avant un usage professionnel.

## Confidentialité et limites

- Maintenir le modèle et les services sur un environnement autorisé ; vérifier la configuration et les flux réseau avant d'importer des dossiers sensibles.
- Ne jamais archiver dans Git les secrets, fichiers `.env`, mots de passe, bases de données privées, dossiers clients ou exports confidentiels.
- Une citation présente dans le document ne suffit pas à démontrer qu'elle justifie un fait. L'analyste doit vérifier la pertinence.
- Le référencement d'un contrôle ISO ne démontre ni sa mise en œuvre ni une conformité certifiée.
- Avant un pilote en entreprise : vérifier isolation des évaluations, contrôle des accès, sauvegardes, restauration, cohérence des exports et qualité mesurée sur des données de référence.

## Documentation et perspectives

Le [rapport de projet final](CyberRisk_AI/docs/CyberRisk_AI_Rapport_de_projet_final.pdf) et le [rapport initial](CyberRisk_AI/docs/CyberRisk_AI_Rapport_de_projet.pdf) sont disponibles dans `CyberRisk_AI/docs/`. Les axes prioritaires sont la fiabilité des preuves, la cohérence interface/exports, la réduction des appels redondants, la mesure de performance et la recette d'un pilote GRC.

Les modalités de diffusion et de réutilisation sont à définir avant redistribution ; se reporter aux éventuelles licences présentes dans le dépôt.
