# select-nostr-feed

Bot qui prépare une sélection d'articles pour **un compte Nostr**. Il lit des flux RSS, applique tes filtres et
range les articles retenus dans une liste. Sur la page web, tu valides, modifies ou écartes chaque article.
Les notes validées sont signées par un **signer distant** (application sur ton iPhone), puis publiées automatiquement.

- **Rien n'est publié sans validation.**
- **Ta clé nsec n'est jamais sur GitHub** : elle reste dans ton signer distant. Le bot n'a qu'une adresse de connexion, que tu peux révoquer.
- **Le dépôt est public** : la liste d'attente et tes textes personnalisés sont visibles par tous, même avant publication.

## Mise en route

1. **Dépôt** : crée un dépôt **public** nommé `select-nostr-feed`.
2. **Fichiers** : envoie à la racine `select-nostr-feed.py`, `index.html`, `feeds.txt`, `dossiers.txt`, `filtres.txt`, `relays.txt`,
   `settings.txt`, `requirements.txt` et `README.md` (Add file → Upload files).
3. **Droits** : Settings → Actions → General → Workflow permissions → « Read and write permissions ».
4. **Page** : Settings → Pages → Deploy from a branch → `main` / `(root)`.
   Adresse : `https://ton-compte.github.io/select-nostr-feed/`.
5. **Workflow** : Add file → Create new file, nom exact `.github/workflows/select-nostr-feed.yml`, puis colle son contenu.
6. **Signer distant** : crée une adresse `bunker://…` pour ce bot. Elle ne sert qu'à lui.
7. **Secret** : Settings → Secrets and variables → Actions → New repository secret. Nom : `BUNKER_URL`. Valeur : l'adresse `bunker://…`.
   Ne la colle nulle part ailleurs.
8. **Jeton de la page** : Settings (profil) → Developer settings → Fine-grained tokens, uniquement pour ce dépôt.
   Contents = Read and write ; Secrets = Read-only ; Actions = Read and write.
9. **Sur la page** : Administration → Réglages → **Vérifier la liaison**, avec l'iPhone connecté.
   Dans ton signer distant, autorise ce bot à signer les notes (kind 1), et rien d'autre.
10. **Flux** : crée un dossier, ajoute ses flux, enregistre, puis touche **Chercher** dans Publications.

Flux que le site n'a pas laissé lire : « non lu 2× » (orange) : 2 lectures ratées de suite. À partir de 5 : « en erreur » (rouge).
Le bot réessaie à chaque passage. La raison s'affiche dans Suivi.

La première lecture d'un flux mémorise les articles déjà parus sans les proposer. Seuls les suivants arrivent dans la liste.

## Utilisation

**Publications**

- **À valider** : Écarter, Modifier ou Valider. Rien ne part avant « Envoyer mes choix ». Les choix non envoyés sont gardés dans le navigateur.
- **Modifier** : tout le texte est modifiable. « Mentionner un compte » cherche parmi les comptes que tu suis, puis dans tout Nostr,
  ou accepte une npub ou un NIP-05. La personne mentionnée est prévenue par son appli Nostr.
- **Aperçu du lien** : l'image et le résumé viennent du flux, sinon de la page de l'article. Certains sites les refusent :
  la carte montre alors seulement le site et le titre. Chaque appli Nostr affiche ensuite les liens à sa façon.
- **Validées** : les notes en file, puis celles publiées depuis moins de 7 jours. « Remettre à valider » retire une note de la file.
- **Écartées** : articles écartés par toi ou restés sans réponse, récupérables pendant 7 jours.

**Administration**

- **Flux** : une carte par dossier (politique, tech, culture…). Touche un flux pour voir ses réglages et ses filtres. Les filtres communs sont tout en haut.
- **Réglages** : le compte et la liaison avec le signer distant, les délais, puis « Avancé ».
- **Suivi** : les derniers lancements et l'activité.

## Signature à distance

Le signer distant garde ta clé et signe à distance (NIP-46). À chaque note prête, le bot lui envoie le texte par un relais, en message chiffré.
Il vérifie ensuite que la note signée est exactement celle que tu as validée, puis la publie.

- **iPhone éteint ou sans réseau** : la note reste en file, nouvel essai au lancement suivant.
- **Refus** : la note reste en file. Le bot ne resollicite pas le signer distant avant une heure, sauf si tu envoies de nouveaux choix.
- **Couper l'accès** : supprime la liaison dans ton signer distant. Pour la rétablir, crée une nouvelle adresse et remplace le secret `BUNKER_URL`.
- **En cas de vol de l'adresse** : quelqu'un pourrait faire signer ce que tu as autorisé dans ton signer distant. Supprime alors la liaison.

## Relais

Le bot publie **uniquement sur les relais d'écriture du compte** (liste NIP-65, kind 10002), relus avant chaque publication.
Il ne publie et ne modifie jamais cette liste : elle se règle dans une appli Nostr.

- `relays.txt` ne sert qu'à **chercher** cette liste, avec purplepag.es. Une adresse `wss://` par ligne ; `#` devant : inactif.
- Pas de liste : rien n'est publié, et la page affiche une alerte.
- Liste momentanément introuvable : le bot utilise la dernière liste connue.
- Si aucun relais n'accepte une note, elle reste en file et passe après les autres.

## Fichiers

| Fichier | Rôle |
|---|---|
| `select-nostr-feed.py` | le bot |
| `index.html` | la page : publications et administration |
| `.github/workflows/select-nostr-feed.yml` | les lancements automatiques, toutes les 10 minutes |
| `feeds.txt`, `dossiers.txt`, `filtres.txt`, `relays.txt`, `settings.txt` | les réglages, gérés par la page |
| `requirements.txt` | les bibliothèques à installer |

La branche `etat` contient la mémoire. Ne pas la modifier à la main :

| Fichier | Rôle |
|---|---|
| `attente.json` | la liste d'articles et leur statut |
| `state.json` | les articles déjà vus, l'activité, l'état de la liaison |
| `exclus.json` | les articles exclus par les filtres (7 jours) |
| `choix/` | les choix envoyés par la page, supprimés une fois appliqués |

## Format de settings.txt

```
frequence: 20
intervalle: 10
expiration: 7
client: Ma sélection
jeton_expire: 2027-03-20
```

- `frequence` : minutes entre deux lectures des flux, multiple de 10.
- `intervalle` : minutes minimum entre deux notes, multiple de 10. `0` : toutes à la suite.
- `expiration` : jours avant d'écarter un article resté sans réponse. `0` : sans limite.
- `client` (facultatif) : certaines applis Nostr affichent « via Ma sélection » sous la note.
- `jeton_expire` (facultatif) : date d'expiration du jeton, pour le rappel affiché par la page.

## Format de feeds.txt

Une ligne par flux : adresse, nom, emoji, hashtags, `max=N`, `categories=non`, `dossier=theme`. Seuls l'adresse et le nom sont obligatoires.
Chaque flux a un nom différent, qui sert à ses filtres.

```
https://fr.euronews.com/rss euronews 🇪🇺 #Euronews dossier=politique
https://www.france24.com/fr/rss france24 📺 #France24 max=3 dossier=politique
```

- `max=N` : au plus N articles de ce flux proposés à chaque lecture, les plus récents. Les autres sont ignorés.
- `categories=non` : pas de hashtags tirés des catégories de l'article.
- `dossier=theme` : le dossier du flux. Sans cette option, il est rangé dans « Sans dossier ».

## Format de dossiers.txt

Une ligne par dossier, dans l'ordre d'affichage. Les dossiers rangent les flux par thème ; les filtres restent propres à chaque flux.

```
politique #politique #actualites
tech #tech
culture #culture pause
```

- Les hashtags du dossier sont ajoutés aux notes de tous ses flux, avant ceux du flux et sans doublon.
- Hashtags changés (dossier ou flux) : les articles « À valider » sont mis à jour au passage suivant du bot.
  Une note que tu as modifiée, validée ou déjà publiée ne change pas.
- `pause` : les flux du dossier ne sont plus lus. À la reprise, les articles parus pendant la pause ne sont pas proposés.
  Les articles déjà dans la liste y restent, et les notes validées sont publiées normalement.

## Format de filtres.txt

Une règle par ligne. Le texte est cherché dans l'URL (`url`), le titre (`titre`) ou les
catégories (`categorie`) de l'article. Majuscules et accents ne comptent pas.

**Exclusions** : un article qui correspond n'est pas proposé à la validation.

```
url: /vidéo/                    pour tous les flux : l'URL contient « /vidéo/ »
titre: 🔴                       pour tous les flux : le titre contient « 🔴 »
lexpress url: /styles/          seulement pour le flux lexpress
```

**Inclusions** (facultatives, flux par flux) : le flux ne retient que les articles qui
correspondent à au moins une de ses règles `seulement`, puis applique les exclusions.

```
rugby inclusion: oui            active les règles « seulement » du flux rugby
rugby seulement titre: rugby
rugby seulement categorie: Rugby
rugby ignorer url: /sport/      la règle commune « url: /sport/ » ne s'applique pas à rugby
```

La page range le fichier toute seule : d'abord les règles de tous les flux, puis dossier par dossier et flux par flux.
Dans chaque bloc, les règles suivent le même ordre : catégorie, titre, URL.

```
# ========== TOUS LES FLUX ==========

# Exclure
titre: horoscope
url: /sport/

# ========== DOSSIER politique ==========

# --- gazette ---
gazette inclusion: oui
# Retenir seulement
gazette seulement categorie: Politique
gazette seulement titre: budget

# Exclure
gazette titre: sondage
gazette url: /culture/
```

Les titres (lignes qui commencent par `#`) servent à la lecture : le bot les ignore, et la page les réécrit.

- Sans la ligne `inclusion: oui`, les règles `seulement` du flux sont en pause.
- Avec `inclusion: oui` mais aucune règle `seulement`, tout ce qui n'est pas exclu est retenu.
- `seulement`, `ignorer` et `inclusion` ne peuvent pas servir de nom de flux.

Sans fichier `filtres.txt`, tous les articles sont proposés. Pour vérifier des règles sans rien
publier : bouton **Tester les flux et les filtres** de la page ; les articles
sont marqués SÉLECTIONNÉ ou EXCLU, avec la règle en cause.

## Bon à savoir

- GitHub peut retarder ou sauter un lancement automatique : les délais sont des minimums.
- Une note déjà publiée ne peut plus être modifiée ni retirée depuis la page.
- Un lien déjà proposé n'est pas proposé une seconde fois, même depuis un autre flux.
- Les hashtags et les liens du texte final sont ajoutés automatiquement aux tags Nostr de la note.
- Les paramètres de suivi publicitaire (`utm_…`, `at_…`, `xtor`…) sont retirés des liens proposés.
