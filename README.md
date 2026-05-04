# Immoweb Scraper

Un outil de scraping en Python conçu pour extraire les annonces immobilières (locations et ventes) depuis le site [Immoweb.be](https://www.immoweb.be). Ce projet utilise des techniques avancées pour contourner les protections anti-bot (comme DataDome et Cloudflare) en simulant des navigateurs réels et en utilisant des requêtes TLS camouflées.

## Fonctionnalités

- **Extraction ultra-détaillée (Deep Scraping)** : Visite optionnelle des pages de chaque annonce en parallèle pour récupérer la description complète, les équipements (jardin, terrasse, chauffage), les données de l'agence (email, téléphone, site web) et toutes les photos associées.
- **Deux modes de fonctionnement** :
  - `home` : Rapide mais limité, parse les annonces intégrées sous forme de JSON sur la page d'accueil.
  - `browser-search` : Utilise un vrai navigateur (`nodriver`) pour naviguer dans les pages de résultats de recherche et extraire un grand volume d'annonces.
- **Contournement anti-bot avancé & dynamique** : 
  - Utilise `curl_cffi` pour imiter l'empreinte TLS de Chrome et `nodriver` pour une navigation intraçable.
  - **Fake-Useragent** intégré pour générer des en-têtes récents dynamiquement.
  - **Rotation de proxies** disponible pour les collectes à grande échelle.
- **Résilience et Sauvegarde Incrémentale** : Sauvegarde automatiquement les données extraites au format `.csv` et `.json` **pendant** le processus (checkpointing) pour ne rien perdre en cas de crash.
- **Exécution Parallèle** : Possibilité d'ouvrir plusieurs onglets simultanément pour accélérer la récupération des données détaillées.
- **Typage statique et orienté objet** : Code robuste et facile à étendre grâce à l'utilisation des Dataclasses.

## Structure du Projet

```text
.
├── data/                       # Dossier où sont sauvegardés les fichiers CSV et JSON générés
├── immoweb_scraper/            # Package principal
│   ├── __init__.py
│   └── scraper.py              # Logique principale du scraper et traitement des données
├── scripts/
│   └── scrape_immoweb.py       # Point d'entrée CLI pour exécuter le scraper
├── tests/                      # Tests unitaires (Pytest)
├── requirements.txt            # Dépendances du projet
└── README.md                   # Ce fichier
```

## Prérequis

- Python 3.9+ (recommandé 3.10+)
- Google Chrome installé sur la machine (requis pour `nodriver`)

## Installation

1. Clonez ce dépôt ou naviguez vers le dossier du projet :
   ```bash
   cd /chemin/vers/votre/projet
   ```

2. Créez un environnement virtuel et activez-le :
   ```bash
   python -m venv venv
   source venv/bin/activate  # Sur macOS/Linux
   # ou
   # venv\Scripts\activate   # Sur Windows
   ```

3. Installez les dépendances :
   ```bash
   pip install -r requirements.txt
   ```

## Utilisation

Le script principal se trouve dans le dossier `scripts`. Vous pouvez l'exécuter avec différentes options.

### Utilisation basique (Recherche via navigateur)
Par défaut, le script lance une recherche avec le navigateur (`browser-search`), ce qui permet de récupérer plus de résultats.

```bash
python scripts/scrape_immoweb.py
```

### Options de la ligne de commande

Le script accepte plusieurs arguments pour personnaliser la recherche :

```bash
python scripts/scrape_immoweb.py --help
```

- `--mode` : `home` ou `browser-search` (défaut : `browser-search`).
- `--max-items` : Nombre maximum d'annonces à récupérer (défaut : 300).
- `--max-pages` : Nombre maximum de pages à parcourir (défaut : 20).
- `--wait-seconds` : Temps d'attente entre les pages pour imiter le comportement humain et éviter d'être bloqué (défaut : 12.0).
- `--scrape-details` : Active la visite de chaque page individuelle pour extraire toutes les données complètes (description, équipements, etc.).
- `--detail-concurrency` : Nombre d'onglets à ouvrir en parallèle lors de l'extraction des détails (défaut : 2).
- `--detail-wait-seconds` : Force un temps d'attente spécifique sur les pages de détails.
- `--proxy-list-file` : Fichier contenant une liste de proxies (un par ligne) pour faire tourner les IPs.
- `--rotate-proxy-every-pages` : Relance le navigateur avec un nouveau proxy après N pages parcourues.
- `--output-csv` : Chemin du fichier de sortie CSV (défaut : `data/raw/immoweb_rentals.csv`). Servira aussi de sauvegarde incrémentale en cours de scraping.
- `--output-json` : Chemin du fichier de sortie JSON (défaut : `data/raw/immoweb_rentals.json`). Servira aussi de sauvegarde incrémentale.
- `--property-types` : Types de propriétés à garder, ex: `APARTMENT` `HOUSE` (défaut : les deux).
- `--manual-unblock-timeout` : En secondes, temps pour garder le navigateur ouvert afin de résoudre manuellement un CAPTCHA si nécessaire.

### Exemple de commande personnalisée

Récupérer uniquement 50 appartements au format JSON et CSV dans un dossier spécifique :

```bash
python scripts/scrape_immoweb.py --mode browser-search --max-items 50 --property-types APARTMENT --output-csv data/mes_apparts.csv --output-json data/mes_apparts.json
```

## Avertissement Légal

Ce projet est fourni à des fins éducatives et de recherche uniquement. Le scraping de sites web peut enfreindre les conditions d'utilisation (Terms of Service) de ces plateformes. Assurez-vous d'avoir le droit d'extraire et d'utiliser ces données avant d'utiliser cet outil à grande échelle. L'auteur n'est pas responsable de l'utilisation qui pourrait être faite de ce code.
