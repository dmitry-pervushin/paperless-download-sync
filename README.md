# impots.gouv.fr → Paperless-ngx

[Version russe](README.ru.md)

Outil local de synchronisation des documents fiscaux depuis l’**espace
particulier** impots.gouv.fr vers Paperless-ngx.

Il permet de :

1. ouvrir le véritable site impots.gouv.fr dans une fenêtre Chromium visible ;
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

## Prérequis

- Python 3.11 ou une version plus récente ;
- un accès à votre espace particulier impots.gouv.fr ;
- une instance Paperless-ngx ;
- un jeton API Paperless appartenant à un utilisateur autorisé à consulter et
  à ajouter des documents ;
- macOS, Linux ou Windows.

## Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m playwright install chromium
cp config.example.toml config.toml
```

Sous Windows, activez l’environnement virtuel avec :

```powershell
.venv\Scripts\Activate.ps1
```

Modifiez ensuite `config.toml` et indiquez l’URL de votre instance Paperless :

```toml
[paperless]
url = "https://paperless.example.net"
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

Ne placez pas le jeton dans `config.toml` et ne le publiez jamais dans le dépôt
Git.

### Taguer les nouveaux documents

Pour appliquer un tag Paperless existant à chaque nouveau document importé,
indiquez son nom dans `config.toml` :

```toml
[import]
tag_names = ["incoming"]
```

Le tag doit déjà exister dans Paperless. La recherche de son nom ne tient pas
compte de la casse. Les documents ignorés parce qu’ils existent déjà ne sont
pas modifiés.

## Utilisation

Pour effectuer une synchronisation complète :

```bash
impots-paperless --config config.toml sync
```

Dans la fenêtre Chromium qui s’ouvre, connectez-vous à impots.gouv.fr et
saisissez le code de sécurité à six chiffres directement sur le site. Aucune
autre information d’authentification ne doit être saisie dans le terminal.

Les étapes peuvent également être exécutées séparément :

```bash
# Télécharger les PDF depuis impots.gouv.fr
impots-paperless --config config.toml download

# Construire ou reprendre l’index SHA-256 de Paperless
impots-paperless --config config.toml paperless-index

# Importer uniquement les PDF absents de Paperless
impots-paperless --config config.toml import
```

Fichiers générés :

- `downloads/` : PDF originaux et fichier `manifest.json` ;
- `paperless-index.json` : cache local des empreintes des originaux Paperless ;
- `sync-report.json` : rapport contenant les résultats `imported`, `skipped`
  et `failure`.

L’index Paperless est enregistré régulièrement. Une indexation interrompue
peut donc être reprise sans recommencer depuis le premier document.

Les exécutions répétées sont sûres : la déduplication compare le contenu exact
des fichiers, et non uniquement leur nom.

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
