# 3dxtrad

Ouvre **3dxtrad** depuis le Bureau ou la recherche Windows, puis rejoins une room dans 3DXChat. La connexion initiale peut prendre quelques secondes.

- Survole un message dans le jeu et clique sur **Traduire**, ou choisis un message directement dans le panneau.
- Écris en français et clique sur **Envoyer** ou appuie sur **Entrée** pour envoyer en anglais. Le bouton **EN** affiche un aperçu, tout comme **Maj+Entrée**. Commence ton message par `/me ` pour l’envoyer comme une action dans le jeu.
- Après un aperçu, tu peux retoucher l’anglais et cliquer sur **Envoyer ce texte**. 3dxtrad envoie ce texte tel quel et évite un deuxième appel à OpenAI. La confirmation se fait en arrière-plan. Si elle expire, **Récupérer le texte** te permet de reprendre le brouillon une fois le champ libre.
- Dans **Paramètres → Traduction → Ton de mes messages**, choisis **Abrégé**, **Naturel**, **Familier** ou **Soutenu**. Les trois premiers gardent le style chat en évitant les points finaux ajoutés. Le ton s’applique à l’aperçu et à l’envoi. Avec le moteur local, les différences de formulation reposent sur des règles simples.
- Saisis `/roll`, `/rollx` ou une variante numérique comme `/roll100` et appuie sur **Entrée**. 3dxtrad transmet la commande au jeu telle quelle, sans traduction.
- Le bouton **☺** ouvre les émojis de 3DXChat. Sélectionne-les dans la grille, puis clique sur un émoji ajouté au brouillon pour le retirer. Les extras s’affichent sous leur nom quand ils n’ont pas d’équivalent Unicode.
- Fais défiler le fil pour relire la discussion. Il suit les nouveaux messages tant que tu es en bas. Le panneau reste visible à l’envoi.
- **Local** affiche le chat de la room, même si un MP est ouvert dans le jeu. Tu peux y lire et traduire les messages, puis répondre dans la room depuis le champ de saisie.
- **Live** active ou désactive la traduction automatique de l’onglet affiché. Tous les onglets démarrent en mode normal. Une pulsation verte signale les onglets en Live.
- Un onglet contenant des messages non lus pulse en ambre et affiche leur nombre. Ouvre l’onglet ou descends en bas du fil pour les marquer comme lus.
- Dans **Paramètres → Interface**, désactive **Clignotement du Local** pour garder son compteur sans animation.
- **Tout traduire** traduit les messages reçus encore en version originale dans l’onglet affiché. La petite icône à deux flèches traduit une seule bulle. Les deux commandes utilisent le moteur sélectionné dans les deux modes.
- Les MP ouverts dans 3DXChat apparaissent dans le panneau. Le traducteur sélectionne le canal correspondant dans le jeu au moment de l’envoi.
- La croix d’un MP masque son onglet dans le traducteur. Clique sur le MP dans 3DXChat pour le réafficher. Le Local reste disponible.
- Les onglets de MP se placent à droite par défaut. Choisis leur côté dans **Paramètres → Interface**, puis clique sur **Enregistrer**.
- Dans **Paramètres → Apparence**, règle la transparence et les couleurs du fond, de l’accent et de chaque côté de la conversation. L’aperçu montre les couleurs avant l’enregistrement.
- Fais glisser la poignée en bas à gauche du panneau de chat pour redimensionner la fenêtre. La barre de saisie reste en bas et le fil s’adapte à l’espace disponible.
- **Ctrl+Alt+R** rouvre le panneau depuis le jeu. Fais glisser la barre avec le pseudo pour déplacer le panneau.
- Garde le champ du jeu vide avant d’envoyer. Le traducteur vérifie le canal actif, le champ de saisie et le texte final avant de valider.

Le panneau garde en mémoire les messages vus tant que le MP reste ouvert. Lorsqu’un message réapparaît après un redémarrage, sa traduction est récupérée depuis le cache local. Les traductions sont protégées par Windows pour ton compte utilisateur. Pour utiliser le bouton de survol, garde le jeu au premier plan. Si le plein écran exclusif masque le bouton, utilise le plein écran fenêtré ou sélectionne le message dans le panneau.

## Traduction avec OpenAI

Ouvre **Paramètres → Traduction → OpenAI**, choisis un modèle ou saisis son identifiant, puis entre ta clé API et enregistre. Windows protège la clé pour la session utilisateur avec DPAPI. Le moteur accepte aussi la variable d’environnement `OPENAI_API_KEY` si aucune clé n’est enregistrée.

Le moteur local est sélectionné au départ. En mode OpenAI, les textes à traduire sont transmis à l’API et les appels utilisent le quota du compte. L’option **En Live, traduire aussi les messages déjà chargés** étend la traduction automatique à l’historique chargé. Les appels utilisent [l’API Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) avec `store: false`.

## Installation et compatibilité

L’installateur Windows 10 ou 11 x64 inclut le moteur et les deux modèles de traduction hors ligne. Le dossier proposé est `%LOCALAPPDATA%\Programs\RommIA\3dxtrad`. La lecture directe a été développée pour le client 3DXChat 3.4. Une mise à jour du jeu peut nécessiter d’adapter le lecteur.

Les messages sont lus directement depuis le processus Windows de 3DXChat et traduits sur le PC avec les [modèles Argos](https://data.argosopentech.com/argospm/v1/) quand le moteur local est sélectionné. Le mode direct utilise la mémoire en lecture seule. La saisie et l’envoi passent par les actions normales du champ de chat, après vérification du MP, du focus et du texte traduit. Le cache sur disque contient les traductions et les empreintes des messages.
