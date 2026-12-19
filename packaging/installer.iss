; 小瑞日常 Windows 安装包脚本（Inno Setup 6）
; 由 packaging\build_installer.bat 调用；消费仓库根目录的 ReaDouLuo-green-v2.10.0.zip 解压结果 dist\green
#define AppName "小瑞日常"
#define AppVersion "2.10.0"
#define AppPublisher "ReaDouLuo"
#ifndef GreenDir
  #define GreenDir "..\dist\green"
#endif
#ifndef OutputDir
  #define OutputDir ".."
#endif

[Setup]
AppId={{8F3C2A6E-4B7D-4A0E-9C2B-7A1E5D3C9F10}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\ReaDouLuo
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=小瑞日常-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName} {#AppVersion}
UninstallDisplayIcon={sys}\shell32.dll
CloseApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce

[Dirs]
; 安装到 Program Files 后，允许普通用户运行期写入 site-packages、日志与 客户端/config.json
Name: "{app}"; Permissions: users-modify
; 用户数据目录：授权码/水位线/吊销列表（%LOCALAPPDATA%\ReaDouLuo），卸载时保留
Name: "{localappdata}\ReaDouLuo"; Flags: uninsneveruninstall; Permissions: users-modify
Name: "{userappdata}\ReaDouLuo"; Flags: uninsneveruninstall

[Files]
Source: "{#GreenDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\绿色启动.bat"; WorkingDir: "{app}"; Comment: "启动小瑞日常（首次运行会初始化依赖）"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\绿色启动.bat"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\绿色启动.bat"; WorkingDir: "{app}"; Description: "立即启动 {#AppName}（首次运行会初始化依赖）"; Flags: postinstall nowait skipifsilent shellexec runasoriginaluser

[UninstallDelete]
; 清理运行期生成的标记/日志与 pip 安装的 site-packages；不删除 %LOCALAPPDATA%\ReaDouLuo 用户数据
Type: files; Name: "{app}\绿色启动.log"
Type: files; Name: "{app}\python\.green_ready"
Type: files; Name: "{app}\python\.use_system_chrome"
Type: filesandordirs; Name: "{app}\python\Lib\site-packages"
Type: filesandordirs; Name: "{app}\replica\__pycache__"
