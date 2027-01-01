# select-nostr-feed

Ce bot lit des flux RSS, filtre les articles et les met en attente. Sur une page web, tu les valides, modifies ou écartes.
Les notes validées sont publiées sur **un compte Nostr**.

- **Rien n'est publié sans validation.**
- **La clé nsec n'est jamais sur GitHub** : elle reste dans un signer distant (NIP-46).
- **Le dépôt est public** : les articles en attente et tes textes sont visibles par tous, même avant publication.

## Installation

1. Crée un dépôt **public** `select-nostr-feed` et envoie tous les fichiers à la racine.
2. Crée le fichier `.github/workflows/select-nostr-feed.yml` et colle son contenu.
3. Settings → Actions → General → Workflow permissions : « Read and write permissions ».
4. Settings → Pages → Deploy from a branch : `main` / `(root)`. La page est à l'adresse `https://ton-compte.github.io/select-nostr-feed/`.
5. Dans le signer distant, crée une adresse `bunker://…` réservée à ce bot, limitée à la signature des notes (kind 1).
6. Settings → Secrets and variables → Actions : ajoute le secret `BUNKER_URL` avec cette adresse. Ne la colle nulle part ailleurs.
7. Dans les réglages de ton profil GitHub → Developer settings, crée un jeton « fine-grained » limité à ce dépôt :
   Contents = Read and write, Actions = Read and write, Secrets = Read-only.
8. Ouvre la page, connecte-toi avec ce jeton, puis touche Administration → Réglages → **Vérifier la liaison**.
9. Dans Administration → Flux, crée un dossier, ajoute ses flux et enregistre.

La première lecture d'un flux mémorise les articles déjà parus sans les proposer.

## Utilisation

**Publications**

- **À valider** : Écarter, Modifier ou Valider, puis **Envoyer mes choix**. Rien ne part avant.
- **Validées** : les notes en file, puis celles publiées depuis 7 jours.
- **Écartées** : récupérables pendant 7 jours.
- **Chercher de nouveaux articles** : lit les flux sans attendre. Compte une à deux minutes.

**Administration**

- **Flux** : dossiers, flux et filtres.
- **Réglages** : liaison avec le signer distant, délais, options avancées.
- **Suivi** : derniers lancements et activité.

**Résumé par ChatGPT** (facultatif) : enregistre l'adresse d'un projet ChatGPT dans Réglages → Avancé.
**Résumer** copie le lien de l'article et ouvre le projet ; **Coller le résumé** remplace le titre par la réponse copiée.
L'adresse reste dans le navigateur.

## Fonctionnement

- **Signature** : le signer distant doit être joignable. Sinon, la note reste en file jusqu'au lancement suivant.
  Après un refus, nouvel essai au bout d'une heure, ou dès que tu envoies de nouveaux choix.
- **Couper l'accès** : supprime la liaison dans le signer distant, surtout si l'adresse `bunker://` a pu être vue.
- **Relais** : le bot publie uniquement sur les relais d'écriture du compte (NIP-65) et ne modifie jamais cette liste.
  Sans liste, rien n'est publié. `relays.txt` sert seulement à la trouver.
- **Flux illisible** : orange dès le premier échec, rouge à partir du cinquième. Le bot réessaie à chaque lecture.
- **Délais** : ce sont des minimums, car GitHub peut retarder ou sauter un lancement.
- **Doublons** : un lien déjà proposé ne l'est pas une seconde fois, même par un autre flux.
- **Note publiée** : elle ne peut plus être modifiée ni retirée depuis la page.

## Fichiers

| Fichier | Rôle |
|---|---|
| `index.html` | la page |
| `select-nostr-feed.py` | le bot |
| `.github/workflows/select-nostr-feed.yml` | les lancements automatiques |
| `requirements.txt` | les bibliothèques du bot |
| `essais.py` | les essais à lancer après une modification |
| `feeds.txt`, `dossiers.txt`, `filtres.txt`, `relays.txt`, `settings.txt` | les réglages, gérés par la page |

La branche `etat` contient la mémoire du bot : ne la modifie jamais à la main.

## Format des réglages

La page écrit ces fichiers. Une ligne qui commence par `#` est ignorée.

**settings.txt**

```
frequence: 20              minutes entre deux lectures (multiple de 10)
intervalle: 10             minutes entre deux notes (multiple de 10 ; 0 : à la suite)
expiration: 7              jours avant d'écarter un article sans réponse (0 : jamais)
client: Ma sélection       facultatif : mention « via … » sous les notes
jeton_expire: 2027-03-20   facultatif : rappel d'expiration du jeton
```

Le bot s'arrête s'il trouve un autre réglage. Les explications ci-dessus ne s'écrivent pas dans le fichier.

**dossiers.txt** : nom en un seul mot, hashtags, `pause` (flux non lus).

```
Politique #politique #actualites
Culture #culture pause
```

**feeds.txt** : adresse et nom obligatoires, puis emoji, hashtags et options.

```
https://exemple.fr/rss gazette 📰 #gazette max=3 categories=non dossier=Politique
```

- `max=3` : au plus 3 articles par lecture, les plus récents.
- `categories=non` : pas de hashtags tirés des catégories de l'article.

**filtres.txt** : texte cherché dans `url`, `titre` ou `categorie`, sans tenir compte des majuscules ni des accents.

```
url: /sport/                     exclut, pour tous les flux
gazette titre: sondage           exclut, pour ce flux
gazette ignorer url: /sport/     désactive une règle commune pour ce flux
gazette inclusion: oui           active les règles « seulement » de ce flux
gazette seulement titre: budget  ne retient que les articles correspondants
```

Les exclusions s'appliquent après les règles « seulement ». Pour vérifier sans rien publier : **Tester les flux et les filtres**.

## Essais

```
pip install pyyaml playwright && playwright install chromium
python3 essais.py
```

Tout est simulé : rien n'est publié et aucun réglage n'est modifié.
