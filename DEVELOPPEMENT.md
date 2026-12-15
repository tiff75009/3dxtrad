# Modifier 3dxtrad

3dxtrad traduit le chat Local et les messages privés de 3DXChat et de Match3D Reborn. L’interface est en Rust avec egui. Le moteur Python lit les messages et fournit la traduction hors ligne ou via OpenAI.

Les deux clients utilisent `3DXChat.exe`. Le sélecteur vérifie le titre et le produit déclaré dans `3DXChat_Data/app.info`. Les valeurs persistées sont `3dxchat` et `match3d`. Les préférences par conversation et les clés du cache de Match3D sont préfixées pour préserver les données de 3DXChat.

## Préparer Windows

Sur Windows x64, installe Python **3.13 x64**, Rust avec Cargo et la cible MSVC, ainsi que les outils de compilation Visual C++ avec un SDK Windows. Depuis ce dossier, lance `Installer.cmd`. Il prépare l’environnement Python, télécharge les modèles de langue et compile l’interface.

Pour recompiler après une modification Rust, lance `Compiler l'interface.cmd`. Ouvre ensuite `Lancer le traducteur.cmd` pour tester dans le jeu. Les modifications Python sont prises en compte à la prochaine ouverture du traducteur.

Pour ouvrir la démo avec des conversations fictives, lance cette commande dans PowerShell après la compilation.

```powershell
& '.\interface\target\release\traducteur-3dx.exe' --demo
```

## Où modifier quoi

| Fichier | Rôle |
|---|---|
| `interface/src/main.rs` | Fenêtre de chat, bulles, onglets, non-lus et communication avec le moteur |
| `interface/src/saisie.rs` | Barre de saisie, émojis et bouton d’envoi |
| `interface/src/atlas.rs` et `interface/src/smileys.rs` | Lecture locale de la planche Emoji de TextMesh Pro et affichage dans les textes. Les images du jeu ne sont pas incluses dans l’installateur. |
| `interface/src/reglages.rs` | Paramètres et aperçu d’apparence |
| `interface/src/resize.rs` | Redimensionnement et clics à travers les zones vides |
| `service.py` | Suivi des conversations, mode Live et coordination de la traduction |
| `memoire_jeu.py` | Lecture du chat de 3DXChat. Les structures utilisées correspondent au client 3.4 |
| `moteur.py` et `fournisseurs.py` | Traduction locale, intégration OpenAI et préférences |
| `mises_a_jour.py` | Vérification des versions publiques sur GitHub |
| `cache_traduction.py` | Cache chiffré des traductions |
| `messages_jeu.py` et `reponse.py` | Préservation de `/me` et des émojis, validation du canal et envoi |
| `interface/assets/` et `distribution.nsi` | Icône, métadonnées Windows et installateur |

## Construire un installateur

Après `Installer.cmd`, lance la commande suivante avec **PowerShell 7**. Le script télécharge les outils de distribution nécessaires et produit un EXE avec Python et les modèles embarqués.

```powershell
pwsh -File .\compiler_distribution.ps1 -OutputPath '.\dist\3dxtrad - Installation x64.exe'
```

Sur un compte Windows sans installation de 3dxtrad, tu peux vérifier l’installation, les raccourcis, la traduction et la désinstallation.

```powershell
pwsh -File .\verifier_distribution.ps1 -InstallerPath '.\dist\3dxtrad - Installation x64.exe'
```

Le moteur local fonctionne hors ligne une fois les modèles installés. Pour tester OpenAI, renseigne ta propre clé dans **Paramètres → Traduction**.

## Publier une mise à jour

Pousse le correctif sur `main` du dépôt `tiff75009/3dxtrad`. Le workflow Windows [Publier 3dxtrad](https://github.com/tiff75009/3dxtrad/actions/workflows/release.yml) numérote la compilation, vérifie l’installateur et le publie dans GitHub Releases. Si un autre push arrive pendant la compilation, la version du commit le plus récent prend le relais.

Le numéro de correctif publié augmente à partir de la version de base de Cargo et du numéro d’exécution du workflow. Pour une évolution majeure ou mineure, change la version de base dans `interface/Cargo.toml`, puis mets à jour `Cargo.lock` avec `cargo check --manifest-path interface/Cargo.toml`.

L’appli installée vérifie les versions au démarrage puis toutes les heures, en lisant le fichier `3dxtrad-update.json` joint à la dernière publication. **Installer et relancer** télécharge l’EXE officiel, affiche la progression et vérifie le SHA-256 avant de passer à la fenêtre d’installation. 3dxtrad se relance à la fin. Les préférences et le cache restent dans le profil Windows.
