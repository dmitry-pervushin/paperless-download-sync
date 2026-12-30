# impots.gouv.fr → Paperless-ngx

> Documentation historique de l’adaptateur fiscal. Pour l’installation des deux
> paquets, la configuration et le navigateur partagé, voir le [README actuel](../../README.md).

[Version russe](README.ru.md)

Outil local de synchronisation des documents fiscaux depuis l’**espace
particulier** impots.gouv.fr vers Paperless-ngx.

Il permet de :

1. ouvrir le véritable site impots.gouv.fr dans Google Chrome avec le profil partagé ;
2. vous laisser vous authentifier et saisir le code de sécurité directement
   sur le site officiel ;
3. parcourir chaque année disponible dans la rubrique `Documents`, y compris
   les documents liés qui ne sont pas affichés immédiatement ;
4. enregistrer les PDF uniques ainsi qu’un manifeste local ;
5. comparer le SHA-256 de chaque PDF avec les fichiers originaux déjà présents
   dans Paperless-ngx ;
6. envoyer par API uniquement les fichiers manquants et attendre la fin de
   leur traitement.

L’outil ne lit ni ne conserve votre mot de passe, votre numéro fiscal ou votre
code à usage unique. La session du navigateur reste uniquement dans le dossier
local `.state/`. Le jeton API Paperless est lu depuis une variable
d’environnement.

## Package split

There are two sibling distributions:

- `paperless-import-common`: API client, import workflow, metadata rules,
  SHA-256 index, copy cache, PDF normalization, `paperless-toolbox` and `pdf-cleanup`.
- `impot-paperless-sync`: tax browser adapter and tax title/date policy.

Existing `impots-paperless` commands, YAML, manifest v1 and the Python namespace
`impots_paperless` remain compatible. The local directory and distribution are
named `impot-paperless-sync`; the upstream GitHub URL is unchanged.

`setup-venv.sh` installs both local packages. Set PAPERLESS_IMPORT_COMMON_DIR to
override the sibling path (PAPERLESS_COMMON_DIR remains accepted). Manual install:

```bash
python -m pip install -e ../paperless-import-common -e .
```

When upgrading an old environment, reinstall the common package last, since the
old tax distribution also owned the toolbox launcher. The setup script does this.

```bash
python -m pip install --no-deps --force-reinstall -e ../paperless-import-common
```

Use `impots-paperless` for download/import/sync. PDF normalization is included in
the common distribution; no separate normalization package is needed. The v1
normalization algorithm and cache paths remain compatible; original PDFs are unchanged.

## Prérequis

- Python 3.11 ou une version plus récente ;
- un accès à votre espace particulier impots.gouv.fr ;
- une instance Paperless-ngx ;
- un jeton API Paperless appartenant à un utilisateur autorisé à consulter et
  à ajouter des documents ;
- macOS, Linux ou Windows.

## Installation

Installation automatique :

```bash
./setup-venv.sh
source .venv/bin/activate
```

Utilisez `--recreate` pour recréer l’environnement ou `--dev` pour installer
les dépendances de développement.

Installation manuelle :

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
cp config.example.yaml config.yaml
```

La connexion utilise Google Chrome installé, avec le même profil que Schwab.
Bitwarden est disponible après son installation dans ce profil :
[configuration du navigateur partagé](../shared-browser.md).

Sous Windows, activez l’environnement virtuel avec :

```powershell
.venv\Scripts\Activate.ps1
```

Modifiez ensuite `config.yaml` et indiquez l’URL de votre instance Paperless :

```yaml
paperless:
  url: https://paperless.example.net
```

Créez un jeton API depuis le menu utilisateur de Paperless, dans **My
Profile**, puis définissez-le uniquement dans le terminal courant :

```bash
export PAPERLESS_TOKEN='votre-jeton'
```

Sous PowerShell :

```powershell
$env:PAPERLESS_TOKEN='votre-jeton'
```

Ne placez pas le jeton dans `config.yaml` et ne le publiez jamais dans le dépôt
Git.

### Taguer les nouveaux documents

Les tags et le correspondant communs se définissent dans une règle finale avec
une regex vide. Un `filename_pattern` vide correspond à tout nom de fichier :

```yaml
import:
  normalized_dir: .state/normalized
  rules:
    - filename_pattern: ""
      correspondent_name: Impots.gouv.fr
      tags: [incoming]
```

Le tag et le correspondant doivent déjà exister dans Paperless. La recherche de
leur nom ne tient pas compte de la casse. Les documents ignorés parce qu’ils
existent déjà ne sont pas modifiés.

Les métadonnées partagent une liste `rules` de règles regex.
Toutes les règles correspondantes ajoutent leurs tags ; le type vient de la
première règle correspondante qui définit `document_type`, et le correspondant
de la première qui définit `correspondent_name`. La regex est
recherchée dans n'importe quelle partie du nom, sans tenir compte de la casse :

```yaml
import:
  rules:
    - filename_pattern: 'Avis_de_taxes_foncieres'
      document_type: "Avis d'impot"
      tags: [impots, taxes-foncieres]
      date: 01/05/$Y
    - filename_pattern: 'Decla_en_ligne'
      document_type: Declaration
      tags: [impots, declaration]
```

Le champ facultatif `title_pattern` recherche une regex dans le titre d'origine.
Lorsque `filename_pattern` et `title_pattern` sont tous deux présents, les deux doivent
correspondre. Cela permet de distinguer des fichiers dont seule l'adresse du
titre diffère.

Le champ facultatif `date` fournit une date de repli au format `DD/MM/$Y`, par
exemple `01/05/$Y`. `$Y` est remplacé par l'année du document et Paperless reçoit
`YYYY-MM-DD`. Une date exacte valide trouvée dans le titre reste toujours
prioritaire ; la règle n'est utilisée qu'en son absence.

Le correspondant, les types de document et les tags doivent déjà exister dans Paperless.
Ils s’appliquent aux nouveaux imports. Pour les appliquer une fois aux documents
déjà identifiés par leur SHA-256 exact, sans téléverser à nouveau les PDF :

```yaml
import:
  update_existing_metadata: true
```

La mise à jour terminée, cette option peut être remise à `false`.
Les tags issus des règles correspondantes sont ajoutés aux tags déjà présents,
sans les remplacer.

## Utilisation

Pour effectuer une synchronisation complète :

```bash
impots-paperless --config config.yaml sync
```

Pour afficher les actions prévues et leurs raisons sans téléversement,
modification des métadonnées ou suppression dans Paperless :

```bash
impots-paperless --config config.yaml --dry-run import
```

Chaque nom de document est affiché en jaune. Une correspondance exacte dans
Paperless apparaît en gris, et une absence en couleur normale du terminal. Les
valeurs de correspondant, type, date et tags sont accompagnées de leur règle ou
source. Les valeurs appliquées sont en bleu vif ; `unset` reste sans couleur.
`NO_COLOR=1` désactive ANSI et `FORCE_COLOR=1` le force lors d'une redirection.
Une ligne cyan terminée par des points de suspension est affichée immédiatement
avant les appels Paperless et normalisations potentiellement longs, sans ligne
`done` supplémentaire.

Avant la comparaison et l'import, chaque original local est normalisé. Les
originaux restent dans `downloads/`; les copies canoniques sont mises en cache
dans `.state/normalized/v1/`. Le SHA-256 est celui de la copie normalisée, et
c'est cette même copie qui est envoyée à Paperless sous le nom de fichier
d'origine. Les exécutions suivantes comparent donc les mêmes octets normalisés
localement et dans Paperless.

Les documents importés par une ancienne version sans normalisation n'auront pas
le même SHA-256. Avant le premier import réel, vérifiez-les avec
`delete-imported-by-name` et supprimez les anciennes copies confirmées afin de
ne pas conserver les deux versions dans Paperless.

`sync --dry-run` réutilise le fichier `downloads/manifest.json` sans ouvrir le
navigateur. Le cache SHA-256 local peut être actualisé.

Dans la fenêtre Chrome qui s’ouvre, connectez-vous à impots.gouv.fr et
saisissez le code de sécurité à six chiffres directement sur le site. Aucune
autre information d’authentification ne doit être saisie dans le terminal.

Les étapes peuvent également être exécutées séparément :

```bash
# Télécharger les PDF depuis impots.gouv.fr
impots-paperless --config config.yaml download

# Construire ou reprendre l’index SHA-256 de Paperless
impots-paperless --config config.yaml paperless-index

# Importer uniquement les PDF absents de Paperless
impots-paperless --config config.yaml import
```

Fichiers générés :

- `downloads/` : PDF originaux et fichier `manifest.json` ;
- `paperless-index.json` : cache local des empreintes des originaux Paperless ;
- `sync-report.json` : rapport contenant les résultats `imported`, `skipped`
  et `failure`.

Avant l'import, le préfixe technique `Visualiser` (ou `Visualiser PDF`) ainsi
que tous les fragments entre parenthèses sont retirés du titre, puis les espaces
superflus sont normalisés.
Si le titre contient un fragment tel que `(le 14/05/2023, à 12:54)`, la date
`2023-05-14` est transmise à Paperless comme date du document (`created`). Une
date absente ou invalide est simplement ignorée.

L’index Paperless est enregistré régulièrement. Une indexation interrompue
peut donc être reprise sans recommencer depuis le premier document.

Les exécutions répétées sont sûres : la déduplication compare le contenu exact
des fichiers, et non uniquement leur nom.

## Paperless toolbox

L’installation fournit également la commande `paperless-toolbox`. Pour trouver
les groupes d’originaux strictement identiques d’après leur SHA-256 :

```bash
paperless-toolbox --config config.yaml duplicates
```

Pour trouver rapidement les documents ayant le même nom de fichier original
(sans tenir compte de la casse) :

```bash
paperless-toolbox --config config.yaml duplicates-by-name
```

Un nom identique signale seulement un doublon potentiel. Utilisez `duplicates`
pour confirmer que le contenu des fichiers est strictement identique.

Pour rechercher les documents Paperless dont `original_file_name` correspond
au nom d'un fichier local présent dans `downloads/manifest.json`, affichez
d'abord le plan :

```bash
paperless-toolbox --config config.yaml delete-imported-by-name
```

Ajoutez `--apply` pour demander une confirmation par groupe de nom avant toute
suppression. Les choix proposés sont `y` (ce groupe), `n` (ignorer), `a` (ce
groupe et tous les suivants) et `q` (arrêter) :

```bash
paperless-toolbox --config config.yaml delete-imported-by-name --apply
```

Le rapport est écrit dans `delete-by-name-report.json`. Le mode global
`--dry-run` ne supprime jamais rien, même avec `--apply`.

Pour comparer des copies PDF débarrassées de leurs métadonnées et réécrites de
façon canonique :

```bash
paperless-toolbox --config config.yaml duplicates-normalized
```

Les candidats partagent le même `original_file_name` ou le même texte normalisé.
Les originaux ne sont jamais modifiés. Les copies peuvent être conservées pour
inspection avec `--keep-normalized .state/normalized-pdfs`.

Pour afficher le NRA (`archive_serial_number`) maximal dans chaque tranche de
1000 numéros :

```bash
paperless-toolbox --config config.yaml nra-max
```

Toutes les commandes de cette section sont en lecture seule, sauf l'exécution
explicitement confirmée de `delete-imported-by-name --apply`.

## Limites importantes

- Il s’agit d’une automatisation du navigateur, car aucune API publique ne permet
  de télécharger les documents de l’espace particulier. Une modification de
  la structure du site impots.gouv.fr peut nécessiter une mise à jour de
  l’outil.
- « Tous les documents » désigne les PDF accessibles dans la rubrique
  `Documents` du compte. Les paiements, la messagerie sécurisée et les
  informations sur les biens immobiliers se trouvent dans d’autres rubriques
  et ne sont pas téléchargés.
- Lors de la première indexation exacte, l’outil télécharge chaque original
  depuis l’API Paperless afin de calculer son SHA-256. Les exécutions suivantes
  utilisent le cache tant que le document n’a pas été modifié.
- Certaines installations Paperless situées derrière un reverse proxy
  produisent des liens de pagination en `http://` alors que l’instance utilise
  HTTPS. L’outil normalise automatiquement ces liens avec l’URL configurée.
- Avec un certificat HTTPS privé, il est préférable d’installer l’autorité de
  certification racine sur la machine. N’utilisez `verify_tls = false` que
  dans un réseau local de confiance.
