"""
Comandos e disparos documentados pela Lexmark, escritos com nossas palavras.

Fontes:
- PLI: Printer Languages and Interfaces Technical Reference (ago/2016). O suporte
  da MX611 vem da tabela "Lexmark-unique PJL commands" da referência MS312.
- MX51x: manual de serviço 7015 (MX310/410/510/511), da mesma geração. Os menus
  da MX611 são muito parecidos, mas cada item precisa ser conferido na máquina.

Ficam fora, de propósito, os comandos de recuperação de senha e o jumper de segurança.
"""

FONTE_PLI = "Referência técnica PJL da Lexmark (2016)"
FONTE_MX51X = "Manual de serviço 7015 (MX51x), a conferir na MX611"

_ARQ = 'DEVICE=flash FILENAME="nome.tipo"'

# (comando, nome, grupo, risco, observação)
PJL = [
    ("LBEEP", "Emite três bipes", "Ações", "baixo", None),
    ("ECHO texto", "Devolve o texto enviado, útil para testar a comunicação", "Consultas", "baixo", None),
    ("INQUIRE variável", "Lê o valor da variável no trabalho atual", "Consultas", "baixo", None),
    ("DINQUIRE variável", "Lê o valor padrão gravado da variável", "Consultas", "baixo", None),
    ("USTATUS DEVICE=ON", "Avisa sozinha quando o estado da impressora muda", "Consultas", "baixo", "Vale enquanto a conexão estiver aberta."),
    ("USTATUS JOB=ON", "Avisa sozinha o andamento dos trabalhos", "Consultas", "baixo", "Vale enquanto a conexão estiver aberta."),
    ("USTATUS PAGE=ON", "Avisa sozinha a cada página impressa", "Consultas", "baixo", "Vale enquanto a conexão estiver aberta."),
    ("USTATUS TIMED=segundos", "Envia o estado em intervalos fixos", "Consultas", "baixo", "Vale enquanto a conexão estiver aberta."),
    ("USTATUSOFF", "Desliga todos os avisos automáticos", "Consultas", "baixo", None),
    ("JOB NAME=\"nome\"", "Abre um trabalho com nome", "Trabalhos", "baixo", "Feche com EOJ."),
    ("EOJ", "Fecha o trabalho aberto por JOB", "Trabalhos", "baixo", None),
    ("COMMENT texto", "Comentário, sem efeito na impressora", "Trabalhos", "baixo", None),
    ("ENTER LANGUAGE=PCL", "Passa o trabalho atual para PCL, PostScript ou outra linguagem", "Trabalhos", "baixo", None),
    ("SET variável=valor", "Muda a variável só no trabalho atual", "Trabalhos", "baixo", None),
    ("DEFAULT variável=valor", "Muda o valor padrão gravado da variável", "Ações", "médio", "Permanece depois de desligar."),
    ("OPMSG DISPLAY=\"texto\"", "Mostra a mensagem e tira a impressora de linha", "Ações", "médio", "Para de imprimir até alguém intervir no painel."),
    ("STMSG DISPLAY=\"texto\"", "Mostra a mensagem e tira a impressora de linha", "Ações", "médio", "Para de imprimir até alguém intervir no painel."),
    ("LPORTROTATE", "Passa para a próxima porta ao fim do trabalho", "Ações", "médio", None),
    ("LESCAPECHAR CHAR=byte PORT=porta", "Troca o caractere de escape de uma porta", "Ações", "alto", "Valor errado faz a porta deixar de entender os trabalhos."),
    ("LFAX PHONENUMBER=\"número\"", "Envia o trabalho atual por fax", "Fax", "alto", "Disca de verdade para o número informado."),
    (f"LOPENFILE {_ARQ} ACCESS=RO", "Abre um arquivo do armazenamento", "Arquivos internos", "médio", "RO lê; WO recria o arquivo e perde o conteúdo; RW e AP permitem gravar."),
    (f"LREADFILE {_ARQ}", "Lê um arquivo aberto", "Arquivos internos", "médio", None),
    (f"LCLOSEFILE {_ARQ}", "Fecha um arquivo aberto", "Arquivos internos", "baixo", None),
    (f"LWRITEFILE {_ARQ}", "Grava em um arquivo aberto", "Arquivos internos", "alto", None),
    (f"LRUNFILE {_ARQ}", "Carrega e executa um arquivo guardado", "Arquivos internos", "alto", None),
    ("LRENAMEFILE DEVICE=flash OLDFILENAME=\"a\" NEWFILENAME=\"b\"", "Renomeia um arquivo", "Arquivos internos", "alto", None),
    (f"LDELETEFILE {_ARQ}", "Apaga um arquivo", "Arquivos internos", "crítico", "Não tem volta."),
    ("LDEFRAG DEVICE=flash", "Recupera espaço da memória flash", "Arquivos internos", "alto", None),
    ("LFORMAT DEVICE=flash", "Formata a memória flash ou o disco", "Arquivos internos", "crítico", "Apaga tudo o que estiver no dispositivo."),
    ("LPROGRAMENG", "Programação do motor de impressão", "Firmware", "crítico", "Aparece só na tabela de suporte, sem sintaxe. Não enviar."),
    ("LPROGRAMRIP", "Programação da placa controladora", "Firmware", "crítico", "Aparece só na tabela de suporte, sem sintaxe. Não enviar."),
    ("LPROGRAMADAPTOR", "Programação do adaptador", "Firmware", "crítico", "Aparece só na tabela de suporte, sem sintaxe. Não enviar."),
    ("LPROGRAMCOFF", "Programação por arquivo COFF", "Firmware", "crítico", "Aparece só na tabela de suporte, sem sintaxe. Não enviar."),
    ("LWRITEOM", "Gravação em memória interna", "Firmware", "crítico", "Aparece só na tabela de suporte, sem sintaxe. Não enviar."),
    ("LENGINEPRT", "Função do motor de impressão", "Firmware", "alto", "Aparece só na tabela de suporte, sem sintaxe."),
]

ENTRADAS = [
    ("menu-3-6", "Entrar no Menu de Diagnóstico", "médio", "Desligar. Ligar segurando 3 e 6 até aparecer a tela de abertura. Para sair, Exit Diags reinicia a impressora."),
    ("modo-3-4-6", "Entrar no modo de motor inválido", "crítico", "Desligar. Ligar segurando 3, 4 e 6 por 10 segundos. Serve só para recarregar firmware."),
    ("modo-7-2-8", "Entrar no modo de recuperação", "crítico", "Desligar. Segurar 7, 2 e 8, ligar e soltar depois de 10 segundos. Serve só para gravar firmware por USB."),
    ("fax-411", "Abrir o menu de serviço do fax", "alto", "Com a impressora em Pronto, digitar **411."),
    ("rede-6-7-9", "Abrir o menu de serviço da rede", "alto", "Redes/Portas > Rede padrão > Configuração da rede padrão, depois segurar 6, 7 e 9."),
]

# (caminho no menu, o que faz, risco)
DIAGNOSTICO = [
    ("Registration > Quick Test", "Imprime a página para conferir o alinhamento", "baixo"),
    ("Registration > margens", "Ajusta as margens da impressão", "alto"),
    ("Scanner Calibration", "Ajusta preto e branco do vidro e do ADF", "alto"),
    ("Print Tests > bandeja", "Imprime páginas de teste da bandeja escolhida", "baixo"),
    ("Print Tests > Print Quality Pages", "Imprime as páginas de qualidade; não dá para cancelar", "baixo"),
    ("Hardware Tests > Panel Test", "Testa o visor", "baixo"),
    ("Hardware Tests > Button Test", "Testa os botões do painel", "baixo"),
    ("Hardware Tests > DRAM Test", "Testa a memória e reinicia a impressora", "médio"),
    ("Hardware Tests > Serial Wrap Test", "Testa a porta serial com plugue de retorno", "baixo"),
    ("Hardware Tests > USB HS Test Mode", "Testa as portas USB; para sair, religar", "médio"),
    ("Duplex Tests > Quick Test", "Imprime a página de alinhamento frente e verso", "baixo"),
    ("Duplex Tests > Top Margin", "Ajusta a margem superior do verso", "alto"),
    ("Duplex Tests > Left Margin", "Ajusta a margem esquerda do verso", "alto"),
    ("Duplex Tests > Sensor Test", "Testa o sensor do duplex", "baixo"),
    ("Duplex Tests > Duplex Feed 1", "Leva uma folha em branco até a parada do duplex", "médio"),
    ("Input Tray Tests > Feed Tests", "Puxa folhas em branco da bandeja escolhida", "médio"),
    ("Input Tray Tests > Sensor Test", "Testa os sensores das bandejas", "baixo"),
    ("Output Bin Tests > Feed Tests", "Leva folhas em branco até a saída", "médio"),
    ("Output Bin Tests > Sensor Test", "Testa o sensor da saída", "baixo"),
    ("Base Sensor Test", "Testa entrada, saída, porta frontal e papel estreito; não acionar com a mão", "médio"),
    ("Device Tests > Quick Disk Test", "Testa o disco sem apagar dados", "médio"),
    ("Device Tests > Disk Test/Clean", "Testa o disco e apaga tudo; cerca de 1h30, sem cancelar", "crítico"),
    ("Device Tests > Flash Test", "Testa a memória flash e apaga tudo; exige formatar depois", "crítico"),
    ("Printer Setup > Defaults", "Troca o padrão de fábrica EUA/fora dos EUA e restaura a NVRAM", "crítico"),
    ("Printer Setup > Printed Page Count", "Mostra o contador de páginas impressas", "baixo"),
    ("Printer Setup > Permanent Page Count", "Mostra o contador permanente", "baixo"),
    ("Printer Setup > Engine Setting", "Ajustes do motor para correções de campo", "alto"),
    ("Printer Setup > Edge to Edge", "Leva as margens até a borda da folha", "médio"),
    ("EP Setup > EP Defaults", "Volta os ajustes do processo de impressão ao padrão", "alto"),
    ("EP Setup > Fuser Temp", "Ajusta a temperatura do fusor", "alto"),
    ("EP Setup > Transfer Adjust", "Ajusta o rolo de transferência", "alto"),
    ("EP Setup > Print Contrast", "Ajusta o contraste da revelação", "alto"),
    ("EP Setup > Charge Roll", "Ajusta a tensão do rolo de carga", "alto"),
    ("EP Setup > Gap Adjust", "Ajusta a distância entre folhas", "médio"),
    ("EP Setup > Auto Dark Adj", "Liga ou desliga o ajuste automático de escuridão", "médio"),
    ("Reports > Menu Settings Page", "Imprime os ajustes do Menu de Diagnóstico", "baixo"),
    ("Event Log > Display Log", "Mostra o histórico de erros", "baixo"),
    ("Event Log > Print Log", "Imprime o histórico de erros", "baixo"),
    ("Event Log > Clear Log", "Apaga o histórico de erros", "alto"),
    ("Scanner Tests > ASIC Test", "Testa a memória do scanner e reinicia", "médio"),
    ("Scanner Tests > Motor Tests", "Aciona os motores do ADF e do vidro", "médio"),
    ("Scanner Tests > Feed Test", "Testa o avanço do ADF ou do vidro", "médio"),
    ("Scanner Tests > Sensor Tests", "Testa os sensores do scanner", "baixo"),
    ("Scanner Tests > Scanner Calibration Reset", "Zera a calibração; só após trocar scanner ou ADF", "crítico"),
    ("Scanner Tests > ADF Magnification", "Ajusta a ampliação do ADF", "alto"),
    ("Exit Diags", "Sai do diagnóstico e reinicia a impressora", "médio"),
]

CONFIGURACAO = [
    ("Maintenance Counter Value", "Mostra o contador do kit de manutenção", "baixo"),
    ("Print Quality Pages", "Imprime as páginas de qualidade; não dá para cancelar", "baixo"),
    ("Reports > Menu Settings Page", "Imprime os ajustes do Menu de Configuração", "baixo"),
    ("Reports > Event Log", "Imprime o histórico de erros", "baixo"),
    ("Panel Menus", "Libera ou bloqueia os menus do painel", "alto"),
    ("PPDS Emulation", "Liga ou desliga a emulação PPDS", "médio"),
    ("Download Emuls", "Liga ou desliga emuladores instalados", "médio"),
    ("Safe Mode", "Mantém funções limitadas quando há defeito; exige religar", "médio"),
    ("Energy Conserve", "Define se o modo de suspensão pode ser desativado", "baixo"),
    ("Fax Low Power Support", "Define se o fax pode dormir", "baixo"),
    ("Min Copy Memory", "Reserva memória mínima para cópia", "médio"),
    ("Num Pad Job Assist", "Permite iniciar trabalhos pelos botões físicos", "baixo"),
    ("Format Fax Storage", "Formata a memória do fax; não desligar durante o processo", "crítico"),
    ("ADF Edge Erase", "Define a borda apagada na digitalização pelo ADF", "médio"),
    ("FB Edge Erase", "Define a borda apagada na digitalização pelo vidro", "médio"),
    ("Scanner Manual Registration", "Alinha o vidro e o ADF depois de trocar peças", "alto"),
    ("Disable Scanner", "Ativa o scanner, desativa tudo ou só o ADF; exige religar", "médio"),
    ("Paper Prompts", "Escolhe a bandeja que pede troca de papel", "baixo"),
    ("Envelope Prompts", "Escolhe a bandeja que pede troca de envelope", "baixo"),
    ("Action for Prompts", "Pergunta, continua ou usa o papel atual", "baixo"),
    ("Jobs on Disk", "Apaga trabalhos em espera no disco", "alto"),
    ("Disk Encryption", "Liga ou desliga a criptografia; formata o disco nos dois casos", "crítico"),
    ("Font Density", "Economiza toner no texto preto", "baixo"),
    ("Font Sharpening", "Muda a nitidez de letras pequenas", "baixo"),
    ("Reduced Curl", "Reduz papel enrolado, com perda de velocidade", "médio"),
    ("Require Standby", "Liga ou desliga o modo de espera", "baixo"),
    ("A5 Loading", "Define o lado de entrada do papel A5", "baixo"),
    ("UI Automation", "Libera testes automáticos na interface", "alto"),
    ("LES Applications", "Liga ou desliga os aplicativos embarcados", "alto"),
    ("Key Repeat Rate", "Define a velocidade de repetição das teclas", "baixo"),
    ("Clear Supply Usage History", "Zera o histórico de uso dos suprimentos", "crítico"),
    ("Clear Custom Status", "Apaga as mensagens personalizadas", "médio"),
    ("USB Speed", "Define a velocidade da porta USB", "médio"),
    ("Automatically Display Error Screens", "Reabre sozinha as telas de erro", "baixo"),
    ("USB PnP", "Muda o modo da USB para compatibilidade com o PC", "médio"),
    ("Restore Factory Defaults > Erase Hard Disk", "Apaga todo o disco, em uma ou várias passagens", "crítico"),
]

# Menu de serviço aberto pelo navegador em http://IP/se
SERVICO_WEB = [
    ("Print SE Menus", "Imprime os menus de serviço", "baixo"),
    ("General", "Mostra versões da rede e da impressora", "baixo"),
    ("History > Print History", "Histórico interno, pedido pelo suporte", "baixo"),
    ("History > Mark History", "Coloca uma marca no histórico", "médio"),
    ("History > History Mode", "Muda o modo do histórico", "médio"),
    ("MAC", "Velocidade da placa, endereço local e keep alive", "alto"),
    ("NVRAM > Dump NVRAM", "Copia o conteúdo da NVRAM", "médio"),
    ("NVRAM > Reinit NVRAM", "Reinicializa a NVRAM", "crítico"),
    ("TCP/IP > netstat -r / arp -a", "Mostra rotas e vizinhos da rede", "baixo"),
    ("TCP/IP > Allow SNMP Set", "Libera ou bloqueia escrita por SNMP", "alto"),
    ("TCP/IP > MTU, Meditech e RAW LPR", "Ajustes finos da rede", "alto"),
    ("TCP/IP > Gather Debug", "Reúne registros para o suporte", "médio"),
    ("TCP/IP > Enable Debug", "Liga o modo de depuração", "alto"),
]

# Páginas do EWS sem formulário: só mostram informação ou entregam arquivo.
EWS_CONSULTAS = [
    ("/cgi-bin/dynamic/printer/PrinterStatus.html", "Status do dispositivo"),
    ("/cgi-bin/dynamic/printer/config/reports/deviceinfo.html", "Informações do dispositivo"),
    ("/cgi-bin/dynamic/printer/config/reports/devicestatistics.html", "Estatísticas do dispositivo"),
    ("/cgi-bin/dynamic/printer/config/reports/eventlog.html", "Resumo do log de eventos"),
    ("/cgi-bin/dynamic/printer/config/reports/MenusPage.html", "Configurações do dispositivo"),
    ("/cgi-bin/dynamic/printer/config/reports/printdirectory.html", "Diretório interno"),
    ("/cgi-bin/dynamic/printer/config/reports/printprofile.html", "Lista de perfis"),
    ("/cgi-bin/dynamic/printer/config/reports/shortcutreport.html", "Lista de atalhos"),
    ("/cgi-bin/dynamic/printer/config/reports/copydest.html", "Atalhos de cópia"),
    ("/cgi-bin/dynamic/printer/config/reports/emaildest.html", "Atalhos de e-mail"),
    ("/cgi-bin/dynamic/printer/config/reports/faxdest.html", "Atalhos de fax"),
    ("/cgi-bin/dynamic/printer/config/reports/ftpdest.html", "Atalhos de FTP"),
    ("/cgi-bin/dynamic/printer/config/reports/printfaxjoblog.html", "Log de trabalhos de fax"),
    ("/cgi-bin/dynamic/printer/config/reports/printfaxcalllog.html", "Log de chamadas de fax"),
    ("/cgi-bin/dynamic/printer/config/gen/tray_viewfactory.html", "Padrões de fábrica das bandejas"),
    ("/cgi-bin/dynamic/printer/config/remote_oppanel.html", "Painel do operador remoto"),
    ("/cgi-bin/sslciphers", "Cifras SSL disponíveis"),
]
