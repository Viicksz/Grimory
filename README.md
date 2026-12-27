# Grimory

Bot de Discord para o RPG de Hogwarts: fichas, combate, Quadribol, feitiços, XP, Taça das Casas e narrativa.

## O dia a dia

| Quero... | Faço... |
| --- | --- |
| Ligar o bot | Dois cliques em `INICIAR_BOT.bat` |
| Desligar o bot | `Ctrl+C` na janela preta |
| Conferir se nada quebrou | Dois cliques em `RODAR_TESTES.bat` |

Depois de mudar o código, desligue e ligue o bot para a mudança valer.

## Onde fica cada coisa

| Pasta | O que tem dentro |
| --- | --- |
| `comandos/` | O que as pessoas veem no Discord: comandos, botões e telas |
| `utils/` | As regras por trás dos comandos: contas, leitura e gravação dos dados |
| `biblioteca/` | Os dados do jogo: fichas, feitiços, poções, criaturas, imagens |
| `tests/` | Testes automáticos. O bot não usa esta pasta para funcionar |
| `scripts/` | Ferramentas avulsas, rodadas à mão, para publicar ou corrigir conteúdo |

`comandos/`, `utils/` e `tests/` têm as mesmas divisões por assunto:

| Assunto | Comandos |
| --- | --- |
| `geral/` | `/ajuda`, `/rolar` |
| `fichas/` | `/ficha`, `/guardar`, `/bolcetinha`, `/loot`, `/abrir-conta`, `/conta`, `/xp`, `/gringots`, `/passagem-de-ano` |
| `biblioteca/` | `/add`, `/edit`, `/remove`, `/executar`, `/preparar`, `/interagir`, `/habilidade`, `/revisar-feiticos` |
| `jogo/` | `/combate`, `/quadribol`, `/time`, `/vassouras`, `/manobras` |
| `hogwarts/` | `/taca-das-casas`, `/gratificação`, `/penalidade`, `/encerrar`, `/recapitular` |

Exemplo: o combate tem as telas em `comandos/jogo/combate.py`, as regras em `utils/jogo/combate.py` e os testes em `tests/jogo/test_combate.py`.

`utils/` não tem a divisão `biblioteca/`: as regras dos feitiços ficam em `utils/jogo/feiticos_combate.py`, e a leitura dos arquivos da biblioteca, em `utils/geral/biblioteca.py`.

## Cuidados

- Não mude os nomes das pastas dentro de `biblioteca/`: o bot procura os dados por esses nomes.
- Os arquivos `.env` guardam as senhas do bot. Nunca envie nem publique esses arquivos.
- `biblioteca/` não vai para o GitHub. A versão que vale é a da Discloud: baixe backups de lá com frequência.
- Todo dia, a partir das 4h, o bot da Discloud envia uma cópia dos textos da `biblioteca/` para o canal privado de backup. As imagens não vão nessa cópia: use o botão Backup do painel da Discloud.
- Para restaurar essa cópia, envie o `.zip` na tela Commit da Discloud. Ele troca os textos atuais pelos do dia da cópia.
- O histórico do GitHub ainda tem dados antigos dos jogadores. Mantenha o repositório privado.

## Instalar em outro computador

1. Instale o Python 3.13 ou mais novo.
2. Copie a pasta do projeto, com o arquivo `.env`.
3. Baixe um backup da Discloud e copie a pasta `biblioteca/` dele para a pasta do projeto.
4. Abra `INICIAR_BOT.bat`. Na primeira vez, ele instala o que falta.
