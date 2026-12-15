# 3dxtrad

Ouvre **3dxtrad**, puis choisis **3DXChat** ou **Match3D Reborn** dans **Paramètres → Interface → Jeu actif**. Clique sur **Enregistrer**. Le panneau se reconnecte sans redémarrage et conserve ce choix. Rejoins une room pour afficher le Local.

Si tu as ouvert plusieurs fenêtres du même jeu, passe au premier plan sur celle que tu veux suivre. 3dxtrad garde cette fenêtre quand tu reviens au panneau. Les brouillons restent associés à leur fenêtre tant que 3dxtrad est ouvert. Le mode Live est à réactiver après un changement de fenêtre de jeu ou de jeu.

- Dans **Paramètres → Interface → Ma langue**, choisis le français, l’anglais, l’espagnol, le russe, l’italien ou l’allemand. Ce choix règle à la fois l’interface et la langue dans laquelle tu écris et lis.
- En haut d’un MP ou du **Local**, choisis la **Langue du chat**. Les réponses entrantes et sortantes sont traduites dans les deux sens. La langue proposée aux nouveaux chats se règle dans **Paramètres → Traduction**.
- Appuie sur **Entrée** ou clique sur **Envoyer**. 3DXChat reçoit la traduction et 3dxtrad garde ta version originale dans ta bulle après confirmation. Survole-la pour relire le texte envoyé. Commence ton message par `/me ` pour l’envoyer comme une action dans le jeu.
- Si le bon chat est déjà ouvert, 3dxtrad privilégie le clavier. Un clic peut encore servir à changer d’onglet, à sélectionner une citation, à ouvrir un profil ou à activer le champ si le clavier ne suffit pas. Après un clic, le pointeur revient à sa position de départ si tu ne l’as pas déplacé et si le jeu est toujours au premier plan.
- Le clic droit sur une bulle permet de copier le texte affiché ou le texte du jeu. Le presse-papiers est utilisé uniquement pour cette commande de copie.
- La confirmation se fait en arrière-plan. Si elle expire, **Récupérer le texte** remet le brouillon dans le champ de saisie.
- Dans **Paramètres → Traduction → Ton de mes messages**, choisis **Abrégé**, **Naturel**, **Familier** ou **Soutenu**. Les trois premiers gardent le style chat en évitant les points finaux ajoutés. Avec le moteur local, les différences de formulation reposent sur des règles simples.
- Saisis `/roll`, `/rollx` ou une variante numérique comme `/roll100` et appuie sur **Entrée**. 3dxtrad transmet la commande au jeu telle quelle, sans traduction.
- Le bouton **☺** ouvre les émojis de 3DXChat. Sélectionne-les dans la grille, puis clique sur un émoji ajouté au brouillon pour le retirer. Les bulles, citations et brouillons affichent les images du jeu, chargées depuis son installation locale. Si une image est indisponible, 3dxtrad affiche le caractère Unicode correspondant ou le nom du smiley.
- Le Local, les MP et les citations affichent les couleurs du jeu. Pour colorer une partie de ton message, écris par exemple `Ordre de lancer : <color=#33f098>Luna, Alex, Sky</color>`. La liste apparaît en vert. Les balises sont conservées à l’envoi et masquées dans la bulle et la copie du texte.
- Fais défiler le fil pour relire la discussion. Il suit les nouveaux messages tant que tu es en bas. Le panneau reste visible à l’envoi.
- **Local** affiche le chat de la room, même si un MP est ouvert dans le jeu. Si la room ne propose pas de canal Local, 3dxtrad indique son indisponibilité et bloque l’envoi dans cet onglet.
- **Live** active ou désactive la traduction automatique de l’onglet affiché. Tous les onglets démarrent en mode normal. Une pulsation verte signale les onglets en Live.
- Un onglet contenant des messages non lus pulse en ambre et affiche leur nombre. Ouvre l’onglet ou descends en bas du fil pour les marquer comme lus.
- Dans **Paramètres → Interface**, désactive **Clignotement du Local** pour garder son compteur sans animation.
- Clique sur les deux flèches à côté d’un message pour le traduire, ou sur **Tout traduire** pour traiter l’onglet entier. Les traductions s’affichent directement dans les bulles. Survole une bulle traduite pour relire le texte original.
- Les réponses citées affichent le pseudo et un extrait du message d’origine dans la bulle. La citation reprend la traduction si le message d’origine a déjà été traduit dans la discussion.
- Pour citer un message, fais un clic droit sur sa bulle, choisis **Répondre en citant**, puis écris et envoie ta réponse. Le message d’origine doit être visible dans le chat du jeu au moment de l’envoi. La croix au-dessus de la saisie retire la citation.
- Les MP ouverts dans 3DXChat apparaissent dans le panneau. Le traducteur sélectionne le canal correspondant dans le jeu au moment de l’envoi.
- Fais un clic droit sur un onglet MP ou sur un message reçu dans le Local, puis choisis **Voir le profil**. La fiche du joueur s’ouvre dans 3DXChat. Dans le Local, le jeu doit encore afficher un message du joueur ou son onglet MP.
- La croix d’un MP masque son onglet dans le traducteur. Clique sur le MP dans 3DXChat pour le réafficher. Le Local reste disponible.
- Les onglets de MP se placent à droite par défaut. Choisis leur côté dans **Paramètres → Interface**, puis clique sur **Enregistrer**.
- Dans **Paramètres → Apparence**, règle la transparence et les couleurs du fond, de l’accent et de chaque côté de la conversation. L’aperçu montre les couleurs avant l’enregistrement.
- Fais glisser la poignée en bas à gauche du panneau de chat pour redimensionner la fenêtre. La barre de saisie reste en bas et le fil s’adapte à l’espace disponible.
- **Ctrl+Alt+R** rouvre le panneau depuis le jeu. Fais glisser la barre avec le pseudo pour déplacer le panneau.
- Garde le champ du jeu vide avant d’envoyer. Le traducteur vérifie le canal actif, le champ de saisie et le texte final avant de valider.

Le panneau garde en mémoire les messages vus tant que le MP reste ouvert. Lorsqu’un message réapparaît après un redémarrage, sa traduction ou ton texte original est récupéré depuis le cache local. Le cache garde les traductions par paire de langues. Ces textes sont protégés par Windows pour ton compte utilisateur.

## Traduction avec OpenAI

Ouvre **Paramètres → Traduction → OpenAI**, choisis un modèle ou saisis son identifiant, puis entre ta clé API et enregistre. Windows protège la clé pour la session utilisateur avec DPAPI. Le moteur accepte aussi la variable d’environnement `OPENAI_API_KEY` si aucune clé n’est enregistrée.

Le moteur local est sélectionné au départ. En mode OpenAI, les textes à traduire sont transmis à l’API et les appels utilisent le quota du compte. L’option **En Live, traduire aussi les messages déjà chargés** étend la traduction automatique à l’historique chargé. Les appels utilisent [l’API Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) avec `store: false`.

## Installation et compatibilité

Le panneau transparent utilise le rendu logiciel de Windows pour limiter la concurrence avec le jeu quand la carte graphique est très sollicitée. Une fois la fenêtre réduite, le panneau cesse de dessiner les animations et le suivi des conversations continue. Si Windows refuse cet affichage, 3dxtrad revient automatiquement au rendu OpenGL. Tu peux aussi le sélectionner au démarrage avec `3dxtrad.exe --opengl`.

L’installateur Windows 10 ou 11 x64 inclut les modèles de traduction hors ligne. Le moteur local passe par l’anglais entre deux autres langues. Le dossier proposé est `%LOCALAPPDATA%\Programs\RommIA\3dxtrad`. La lecture directe a été développée pour le client 3DXChat 3.4.

Les messages sont lus directement depuis le processus Windows de 3DXChat et traduits sur le PC avec les [modèles Argos](https://data.argosopentech.com/argospm/v1/) quand le moteur local est sélectionné. Le mode direct utilise la mémoire en lecture seule. La saisie et l’envoi passent par les actions normales du champ de chat, après vérification du MP, du focus et du texte traduit. Le cache sur disque contient les traductions et les empreintes des messages.
