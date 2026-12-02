# PDF Sizer

Petite application locale pour comparer automatiquement plusieurs réglages de compression PDF. Le résultat n’est proposé à l’enregistrement que s’il est valide et plus léger que l’original. Les fichiers restent sur l’ordinateur et sont traités par Ghostscript.

## Démarrer sur macOS

1. Si nécessaire, installez [Homebrew](https://brew.sh), puis Ghostscript dans Terminal :

   ```sh
   brew install ghostscript
   ```

2. Dans ce dossier, démarrez l’application :

   ```sh
   python3 app.py
   ```

3. Ouvrez `http://127.0.0.1:8765` dans votre navigateur. Laissez la fenêtre Terminal ouverte pendant l’utilisation. Arrêtez l’application avec `Ctrl+C`.

L’application compare plusieurs résolutions et encodages d’images, puis garde le résultat le plus léger qui reste plus petit que l’original. Le mode standard préserve le texte et les éléments vectoriels. Le mode agressif essaie aussi des résolutions plus basses et la conversion des pages en images, ce qui peut rendre le texte non sélectionnable. Si aucun résultat valide n’est plus léger, rien n’est téléchargé. Après une compression réussie, le bouton « Enregistrer sous… » permet de choisir où enregistrer le PDF (si le navigateur prend en charge le sélecteur de fichiers).

Les fichiers source sont supprimés après chaque traitement. Le résultat est téléchargé par le navigateur.
