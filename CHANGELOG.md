# Changelog

Histórico funcional do player (`assets/js/player.js`, `assets/css/player.css`,
`player.html`/`player_template.html`), reconstruído a partir dos relatórios
de sessão deixados pelo Antigravity (outro assistente de código, da Google)
que trabalhou neste projeto antes desta sessão.

**Como ler isto:** cada entrada é o auto-relato daquela sessão do Antigravity
sobre o que ela implementou/corrigiu — não foi reverificado linha a linha por
esta sessão, exceto onde indicado. Não existem commits ou snapshots de código
correspondentes a cada entrada; o histórico do Git começa na tag
`baseline-pre-mixer`, que já contém o resultado acumulado de tudo listado
aqui. Esta lista serve para entender a ordem e o motivo das mudanças, não
para reverter para um ponto intermediário específico.

Fonte: `~/.gemini/antigravity/brain/4e736382-dc90-49a2-8585-11cbf9578576/*.md`
(35 relatórios, 2026-11-15 06:03 → 2026-11-17 00:44).

## 2026-11-15

- **06:03** — Spotify DJ Mixer & transição com fade: correção do esmagamento
  visual dos cards de deck (A/B), estouro de texto na troca de músicas, e
  erro 404 do favicon.
- **07:05** — Atualizações e validação geral do player.
- **13:03** — Auto DJ Platters (discos de vinil animados) e efeitos visuais —
  verificação completa.
- **13:38** — Implementação e validação: visualizador e transições do player.
- **14:03** — Implementação e validação: fila estilo Spotify e efeitos.
- **14:09** — Ajustes visuais e estilização dos botões (linha de status).
- **15:08** — Refinamento dos botões de fechar e alinhamento visual dos modais.
- **15:28** — Correção de erro 403 no streaming e padronização dos cards
  estilo Spotify.
- **15:44** — Correção dos badges dos cards, centralização do play/pause e
  da fila.
- **16:06** — Correções visuais, autoplay e layout do player.
- **16:41** — 111 playlists do Spotify, efeito entrando/saindo e sincronização
  de BPM.
- **17:32** — BPM Sync, fade gradual em tempo real e refinamentos visuais.
- **19:17** — Correções de interface, modos DJ e histórico.
- **19:42** — Correções visuais, espaçamento e modos do player.
- **19:55** — Restauração completa da interface e do player.
- **20:06** — Gerenciamento de espaço e correção de tipografia no player.
- **22:07** — Correção dos modos de atuação DJ e layout do player.
- **22:39** — 33 playlists de Cumbia; motor DJ anti-loop com expansão
  inteligente (evita repetir fora da lista).
- **23:08** — Stems DJ 3-bandas, crossover de frequências, silêncio
  inteligente; playlists Quaraí/Artigas.
- **23:42** — Modo Balada & Club DJ, efeitos especiais (FX) e HUD de
  crossover de 3 barras.

## 2026-11-16

- **00:14** — Expansão do arsenal de efeitos especiais (29 efeitos) e rotação
  inteligente por gênero.
- **01:03** — Correção do layout dos presets acústicos e Equalizador Pro.
- **11:11** — Modo Balada & Club DJ exclusivo, dropdown e efeitos sonoros.
- **11:49** — Console de Estúdio Pro e "cauda suave" nos efeitos DJ.
- **12:12** — Obediência estrita de volume e mudo em todos os efeitos.
- **17:27** — Proteção integral do refrão e "mix jumper" suave.
- **17:54** — Refrão preditivo, ajuste manual e efeitos DJ por gênero.
- **18:48** — Correção e validação dos 4 pontos visuais e do seek.
- **19:30** — Validação: exclusão e movimentação em tempo real (fila/biblioteca).
- **20:38** — Console de Estúdio Pro Extended & Mastering DSP.
- **21:02** — Correções visuais: HUD Drop Hunter e botão fechar do Studio Pro.
- **21:26** — Motor DJ Stems Pro 100% e correções visuais.
- **21:46** — Eliminação de vazamentos: motor DJ Stems multi-gênero zero-bleed.
- **22:25** — Transição de músicas desbloqueada e isolamento vocal absoluto
  (zero bleed).

## 2026-11-17

- **00:44** — Resolução definitiva de 3 problemas visuais e de DSP
  (stems, HUD e transição).

---

A partir daqui (sessão Claude, 2026-11-17) o trabalho segue versionado
normalmente no Git a partir da tag `baseline-pre-mixer` — cada entrada abaixo
corresponde a um commit de verdade (`git log baseline-pre-mixer..HEAD`), não
mais a um auto-relato reconstruído. Ao adicionar trabalho novo, continue essa
lista com uma entrada por mudança significativa.

## 2026-11-17

- **13:44** — Reconstrução deste changelog a partir dos relatórios de sessão
  do Antigravity (ponto de partida: tag `baseline-pre-mixer`).
- **14:15** — Eliminadas as 4 causas-raiz de clipping, desvio de DSP e
  vazamento entre stems.
- **14:48** — Correção do eco e da imagem estéreo desbalanceada do Studio Pro.

## 2026-11-18

- **14:56** — Eliminado o clique audível ao pular na barra de progresso
  (seek).
- **15:38** — Sugestões de "músicas parecidas" da IA ignoravam o gênero da
  faixa-semente; corrigido. Player travava ao trocar Áudio HD ↔ Clipe no meio
  de uma transição; corrigido.
- **15:49** — Trocar entre Áudio HD e Clipe no meio da faixa mantém a posição
  de reprodução.
- **16:22/16:23** — SoundCloud como segunda fonte de descoberta e playlists;
  tocar faixas do SoundCloud, mostrar a etiqueta da fonte, corrigir bugs de
  handoff/gênero.
- **16:28** — Playlists do Spotify viram uma grade de capas em vez de 150
  abas.
- **16:35** — Correção da rolagem da grade de playlists, quebra de linha dos
  filtros de gênero, capas reais do Spotify.
- **17:19** — Botão de play não fazia nada numa página recém-carregada;
  corrigido.
- **17:22** — Arquivo de credenciais da API do Spotify adicionado ao
  `.gitignore`.
- **18:16** — Cada modo de atuação DJ ganha sua própria cor de destaque.
- **20:58** — Tema de cor no site inteiro + transição animada + preset de
  gênero por modo DJ.
- **21:05** — Transição de modo lia como um "flash", não como um fade de fundo
  colorido; corrigido.
- **21:10** — Os painéis reais do player se desmontam e remontam de verdade
  ao trocar de modo.
- **21:17** — Cada card de música visível se desmonta individualmente, depois
  remonta.
- **21:35** — Cascata dos cards era instantânea em vez de escalonada;
  desacelerada para ~8,5s+.
- **21:44** — Capas reais do Spotify para as 2 playlists de Cumbia achadas por
  busca.
- **21:52/22:04** — Player ficava mudo pra sempre quando a faixa seguinte do
  crossfade falhava ao carregar (SoundCloud e depois YouTube quebrado);
  corrigido nos dois casos.

## 2026-11-19

- **04:29** — Transição de modo redesenhada: profundidade 3D de verdade +
  sequência (desmontar → carregar → remontar).
- **04:32** — Versão do asset em cache incrementada pra o navegador pegar o
  CSS/JS novo da transição.
- **04:38** — Tela de carregamento estava presa dentro do painel que ela
  precisa flutuar por cima; corrigido.
- **04:42/04:43/04:45** — Tela de hold do carregamento ganha vida: equalizador
  + brilho pulsante contínuo, partículas subindo + anel girando, faixas de
  aurora boreal fluindo no fundo.
- **04:50 a 05:18** — Várias rodadas de busca de capas reais do Spotify (89,
  depois +14, +18, +1 playlists cobertas); nova playlist de cachengue
  adicionada; filtros de gênero quebrados corrigidos; 120 playlists novas
  adicionadas aos 12 chips de filtro de gênero (10 por chip).
- **11:06** — 5ª rodada de busca acha capas reais do Spotify para mais 81
  playlists.
- **12:51** — Busca livre não ordena mais por BPM; reordenar a fila arrastando;
  confirmação de ações sem travar a tela; remover item único do histórico.
- **12:56** — Botão "Mover" do Histórico não abria o modal (o `video_id`
  sozinho não era capturado); corrigido.
- **13:01** — Filtros da Pesquisa Livre simplificados (sem mexer no Spotify).
- **13:06** — Abas de gênero da Biblioteca e Sugestões agora quebram linha em
  vez de exigir rolagem horizontal.
- **13:09** — Remover 1 música do histórico não removia de primeira nem
  notificava corretamente; corrigido.
- **13:14** — Notificação (`showToast`) ficava escondida atrás de qualquer
  modal aberto; corrigido.
- **13:29** — Auditoria geral: botões quebrados, HUD travado, UI sem estilo,
  timeouts de rede.
- **13:35** — Botão de mudo dos stems não ficava vermelho quando ativo; último
  código morto removido.
- **13:42** — Sistema de curadoria de músicas assistida por IA (favoritas por
  plays/skip rate, promoção automática).
- **13:52** — Curadoria contava cada play em dobro e diluía a taxa de skip
  pela metade; corrigido.
- **14:00** — Descoberta de músicas novas baseada nas favoritas da curadoria.
- **14:09** — Detecção de silêncio do Drop Hunter dava falso positivo quando o
  motor estava em modo "vídeo"; corrigido. Curadoria por favorita individual
  adicionada.
- **17:12** — Logo animado de fone de ouvido, animação de modal saindo do
  botão clicado, e curadoria por faixa individual (trabalho do Antigravity,
  commitado como estava, sem revisão).
- **17:28** — Logo própria (SVG por código, não mais a imagem/GIF) na
  transição de modo, voando do cabeçalho até o carregamento e de volta.
- **17:37** — Logo da transição movida pra uma camada própria (independente
  da opacidade do fundo escuro) e sequência de fases refeita na ordem certa:
  logo sai do cabeçalho → site desmonta → hold → logo volta → site remonta.
- **18:38** — Correção do voo de ida/volta da logo (posição exata do
  cabeçalho, não mais deslocada); cabeçalho entra no sistema de desmontagem
  junto com o resto do site; handoff da logo real só depois do cabeçalho
  remontar; logo troca de cor "pintando" o próprio traço ao chegar no
  carregamento; cor de destaque do site inteiro só muda depois que a
  transição termina, não mais no clique.

## 2026-11-23

- **17:58** — Tratamento de faixas restritas (+18) do YouTube e blindagem contra loops de erro:
  - Cache negativo inteligente no backend (`server.py`) com TTL de 10 minutos para vídeos bloqueados por confirmação de idade ou indisponibilidade, impedindo reexecução infinita do `yt-dlp`.
  - Mensagem de aviso clara no console para vídeos +18 apontando o uso opcional de `cookies.txt` na raiz.
  - Função `skipUnplayableTrack` em `assets/js/player.js`: remove a faixa problemática da fila pendente, desativa repetição unitária para ela, exibe toast amigável e salta automaticamente para a próxima faixa tocável da fila.
  - Bump de versão de cache dos assets (`v=20261123_50`) e rebuild de `player.html`.
- **18:15** — Correção de salto indevido ao voltar faixas, aceleração de recálculo de contexto e estabilização master do DSP:
  - Eliminação de falsa detecção de silêncio durante seek/buffer via janela de segurança de 3.5s, impedindo que voltar a música acione o corte automático e troque de música sozinha.
  - Comportamento padrão de player em `manualTransition('prev')`: se a faixa já tocou por > 3s, o primeiro clique retorna a 0:00 da mesma música; duplo clique rápido salta para a anterior instantaneamente sem crossfade longo.
  - Aceleração de `seekToPercentage`: salto direto de tempo sem atraso de 600ms e micro-ramp suave de 15ms.
  - Recálculo de contexto leve e instantâneo: cancelamento imediato de crossfade ao retroceder na barra e eliminação de toasts repetitivos.
  - Estabilização de áudio no Web Audio DSP: eliminação do efeito de pumping/bombeamento no compressor master (ratio de 3.5:1, release de 250ms, knee suave de 12dB), soft clipping transparente (0.98) e ganhos moderados na console de masterização.
  - Bump de versão de cache dos assets (`v=20261123_51`) e rebuild de `player.html`.
- **18:32** — Criação do arquivo de inicialização e diretrizes `.claude.md`:
  - Padronização de regras de arquitetura DSP, comandos de desenvolvimento (`server.py`, `build_full_player.py`), regras de documentação e diretrizes de interface para agentes Claude/Antigravity.
- **19:40** — Correção real do bypass de restrição +18 (o `cookies.txt` sozinho não bastava mais — YouTube passou a exigir PO Token + solução de desafio JS mesmo com conta logada e idade verificada):
  - Instalação do provedor de PO Token `bgutil-ytdlp-pot-provider` (pacote pip + servidor Node clonado/compilado em `C:\Users\Mbello\tools\bgutil-ytdlp-pot-provider`, fora do repositório), iniciado via `start_pot_server.bat` na porta `127.0.0.1:4416`.
  - Instalação do solver de desafio JS (`yt-dlp-ejs` + runtime Deno via `winget install DenoLand.Deno`), detectado automaticamente pelo yt-dlp.
  - `cookies.txt` mesclado: mantém os cookies do Instagram (fallback do `igtoyt`) e passou a incluir cookies reais de sessão logada do YouTube (`SID`, `LOGIN_INFO`, `__Secure-1PSID`, etc.), exportados de uma conta com idade verificada.
  - Confirmado funcionando contra um vídeo +18 real (`J1Gyi8xo0tM`): extração passou a retornar formatos de áudio reais em vez de bloquear com "Sign in to confirm your age".
  - Documentado em `CLAUDE.md` para instâncias futuras do agente.
- **20:05** — Movido o servidor do PO Token (`bgutil-ytdlp-pot-provider`) do diretório temporário pra local permanente `C:\Users\Mbello\tools\bgutil-ytdlp-pot-provider`, fora do repositório; criado `start_pot_server.bat` na raiz pra subir ele antes de `python server.py`.
- **20:40** — Teste geral do player + revisão de `server.py` (sem alterações de código, só diagnóstico e documentação):
  - **Achado crítico**: o `winget install DenoLand.Deno` só atualiza o PATH que processos *novos* herdam — um `server.py` já rodando (ou iniciado num shell aberto antes da instalação) fica sem `deno` no PATH, e aí `get_audio_info` falha com "Requested format is not available" pra faixas normais e +18 igualmente, sendo classificado erroneamente como "restrição +18" pelo `skipUnplayableTrack`. Reiniciar o terminal/servidor depois de instalar o Deno resolve.
  - Confirmado ao vivo: 3 faixas da biblioteca que pareciam "+18" na real falhavam só por isso; reiniciando `server.py` com o Deno no PATH, as mesmas faixas tocaram normal.
  - Revisão completa de `server.py` (1661 linhas): nenhum lock protege leitura-modificação-escrita dos JSONs compartilhados (`pending_queue.json`, `complete_library.json`, `playback_history.json`, `track_stats.json`) sob o `ThreadingMixIn` — risco real de corrida/corrupção em cliques quase simultâneos. `/api/sync-youtube` chama `subprocess.run(["python", ...])` em vez de `sys.executable`. Só `load_queue()` tem cache por mtime; os outros JSONs grandes são relidos do disco a cada request. Detalhes e linhas exatas em `CLAUDE.md`.
  - Nenhum erro de JS no console nas telas testadas (biblioteca, play/pause, Pesquisa Livre com busca real, Equalizador).
- **21:10** — Correção dos bugs de corrida/otimização achados na revisão (sem mudança de comportamento visível, só robustez):
  - `_FILE_LOCK` (trava global) agora protege toda leitura-modificação-escrita dos JSONs compartilhados: fila, biblioteca, histórico, estatísticas.
  - `write_json_atomic()` (escreve em `.tmp` e troca com `os.replace`) evita truncar o arquivo se o processo cair no meio da escrita.
  - `load_library()`/`save_library()` e `load_history()`/`save_history()` centralizam e cacheiam (por mtime, no caso da biblioteca) o acesso a `complete_library.json`/`playback_history.json`, eliminando releitura do disco a cada request.
  - `/api/sync-youtube` agora usa `sys.executable` em vez do literal `"python"`.
  - POST com JSON inválido agora retorna `400` em vez de virar `{}` silenciosamente.
  - Validado: `pytest tests/` (43/43), smoke test via curl de fila/biblioteca/histórico/stats/JSON inválido, e teste manual no navegador sem novos erros de console.
- **2026-11-27** — Revisão com o contrato-de-backend (3 rodadas de avaliador independente + bench) sobre as correções de 21:10:
  - `_FILE_LOCK` virou `RLock` e passou a cobrir a sincronização de `track_stats.json` com o histórico, que também roda em GETs (curadoria/descoberta) e perdia incrementos de "tocou".
  - `load_library()` devolve cópia; o cache só muda depois que a gravação dá certo (antes uma falha de gravação deixava a memória diferente do disco).
  - `write_json_atomic()` tenta o `os.replace` de novo quando o Windows bloqueia (`WinError 5` com leitura concorrente) — antes a escrita se perdia em silêncio.
  - `seen_suggested_ids.json` com trava, mescla e escrita atômica.
  - `/api/spotify/playlists` com cache da resposta já serializada: 45 → ~600 req/s com 10 conexões simultâneas.
  - POST com JSON que não é objeto → 400; falha ao gravar o histórico → 500 em vez de "ok"; subprocesso do sync com timeout.
  - 15 testes novos em `tests/test_server_persistence.py` (58/58).
- **2026-11-27 (2)** — Logging, HTTP/1.1 e o que faltava da revisão:
  - Todos os `print` viraram `logging` com data/hora e nível; o log de acesso por requisição foi pra DEBUG (`LOG_LEVEL=DEBUG` mostra). Terminal limpo sob carga.
  - Erro 500 não devolve mais detalhe interno pro navegador; o stack trace fica só no log.
  - HTTP/1.1 com keep-alive: a mesma conexão serve várias requisições. Ajustes pra nada ficar pendurado: OPTIONS com `Content-Length: 0`, stream de áudio fecha a conexão quando o YouTube não manda tamanho e responde 502 em falha de rede, rede de segurança pra rota sem resposta, conexão ociosa fecha em 75 s.
  - Leitura estrita também na fila, estatísticas e "já vistos": arquivo corrompido não é mais sobrescrito.
  - `json_store.py`: trava entre processos; o `sync_pending_queue.py` não apaga mais faixas adicionadas pelo player durante a sincronização.
  - Vazão com 10 conexões: de +29% a +1544% por rota. 73 testes.

## 2026-12-25

- **Correções pós-atualização do yt-dlp** (`server.py`, `assets/js/player.js`, `player_template.html`, `player.html`):
  - **Demora para iniciar / trocar faixa**: o flag permanente `_YOUTUBE_USE_HLS` foi trocado por `_YOUTUBE_USE_HLS_UNTIL` (TTL de 10 min, depois tenta URL direta de novo), com lock single-flight por `video_id` (`_HLS_LOCKS`) e `ensure_youtube_hls_cached()` com `-nostdin`. `prewarm_audio_cache()` passou a pré-aquecer também o cache HLS, e `updateUpcomingTrackUI()` dispara `POST /api/audio/prewarm` para a próxima faixa.
  - **BPM Sync ficando acelerado sozinho**: `triggerCrossfade()` agora protege os callbacks tardios de `loadAudioSourceForDeck()` e `toAudio.play()` com `currentTransitionId` e `beatmatchHandled`, evitando que `playbackRate` seja sobrescrito de volta para `beatmatchRate` após a rampa; o watchdog também restaura `currentPlaybackSpeed`.
  - **Eliminador universal de silêncio**: `startTimeMonitor()` agora usa `measureRealAudioEnergy()` em todos os modos DJ (com `engineMode === "audio"` e `smartSilenceMode !== "off"`), pulando antes do silêncio final (`curr >= 15`, `remaining <= 20`, 2 ticks de energia baixa) e pulando/catalogando silêncio inicial no modo `auto`.
  - Cache-busting atualizado (`player.js?v=20261225_01`) e `player.html` recompilado (`build_full_player.py`).
- **Otimização de CDN & servidor (`server.py`)**:
  - Pool HTTPS keep-alive com `urllib3.PoolManager` (`_CDN_POOL`, `num_pools=16`, `maxsize=32`, `connect=5s`, `read=15s`) e chunks de **256 KB** (`_STREAM_CHUNK_SIZE`) no proxy da CDN e no `_serve_file_with_range()`.
  - Lock single-flight (`_INFO_LOCKS`) em `get_audio_info()` (+ `noplaylist: True`, `socket_timeout: 8`) evitando chamadas duplicadas ao `yt-dlp`.
  - Lookup direto no cache em disco (`_get_cached_hls_file`, com regex contra path traversal) antes de consultar `yt-dlp`/CDN, sobrevivendo a reinícios do servidor.
  - Cache LRU em RAM dos primeiros 256 KB (`_CDN_HEAD_CACHE`, máx 32 faixas ≈ 8 MB, TTL 10 min) populado pelo `prewarm_audio_cache()` e servido direto para `Range` probes iniciais.
  - Instância `yt_dlp.YoutubeDL` reutilizável por thread (`_get_thread_ydl()`, recriada só quando o `mtime` de `cookies.txt` muda).
  - Tuning TCP no `ThreadingMusicServer`: `request_queue_size = 64` e `TCP_NODELAY` ativo.
  - **Rollback seguro**: `player_skip=["webpage", "configs"]` foi testado e revertido por causar `"Sign in to confirm you're not a bot"` no YouTube (cookies válidos confirmados; faltava o contexto `visitor_data` da página).
- **Benchmark de CDN (`bench_cdn.py`, 8 cenários locais sem risco de 403)**:
  - Pontuação geral: **98.2 / 100** (subiu de 97.8/100).
  - C1 Cold start / Handshake (TTFB): `80.7 ms -> 29.5 ms` (**-63.4%**, `0` novas conexões).
  - C2 10 Seeks / Range sequenciais: `851 ms -> 302 ms` (p95 `98.9 -> 30.6 ms`, **-64.5%**).
  - C3 6 requisições simultâneas (single-flight): `6 -> 1` extração `yt-dlp` (**-83%**).
  - C4 Tamanho de chunk (4 MB): `64K = 123.6 MB/s`, `128K = 131.9 MB/s`, `256K = 129.7 MB/s`, `512K = 129.2 MB/s` (**+6.7%**).
  - C5 Origem: HLS síncrono `~1170 ms` / CDN direta `29.7 ms` vs disco local **`0.17 ms`** (**-99.4%**).
  - C6 Troca de faixa: `296.3 ms -> 30.4 ms` com prewarm (**-89.7%**).
  - C7 Probe inicial (`Range`): `29.5 ms -> 0.009 ms` com RAM head cache (**-99.97%**).
  - C8 Init `YoutubeDL`/faixa: `72.59 ms -> 0.0005 ms` thread-local (**-100.0%**).
- **Testes e validação**:
  - `node --check assets/js/player.js`: OK.
  - `py -m py_compile server.py`: OK.
  - `py -m pytest tests/ -q`: **76 passed** (12.78s).
  - Auditoria geral via Playwright no player real (`http://localhost:5050/player.html`): **22/22 PASS | 0 FAIL | 0 page errors | 0 console errors** cobrindo Pro Audio/volume/mute/Studio Pro, Stems (8 perfis), BPM Sync/keylock/guard, Silêncio (intro + outro), DJ FX (`airhorn`, `dub_echo`), crossover 3 bandas (`0% -> 50% -> 100%`), `triggerCrossfade`/`cancelTransition`, Drop Hunter e prewarm.

## 2026-12-29

- **Pesquisa Livre & Histórico (`assets/js/player.js`)**:
  - Corrigido `addTrackToPlaylist()` (branch `isSearchCard`) para re-renderizar `renderSearchResults()` ao salvar, exibindo imediatamente `Na Playlist` + `Mover`.
  - Adicionado `removeTrackFromLibraryQuick(videoId)` para remover da biblioteca ao clicar de volta em `Na Playlist` (Pesquisa Livre) ou `Na Biblioteca` (Histórico), voltando para `Favoritar` / `Salvar na Biblioteca` e ocultando `Mover`.
  - Aplicado em todas as listas/playlists do player (`renderSearchResults`, `renderQueueList`, `renderSuggestionsList`, `loadTrackCurationNovidades`/`saveTrackNovidadeToLibrary`, `curationDiscoveryTrackCardHtml` e Histórico).
  - Cache-busting atualizado (`player.js?v=20261229_03`), `player.html` recompilado e validado via Playwright (`PESQUISA_LIVRE: PASS`, `HISTORICO: PASS`, `SUGESTOES: PASS`, `CURADORIA_DESCOBERTA: PASS`, `0 page errors`).
