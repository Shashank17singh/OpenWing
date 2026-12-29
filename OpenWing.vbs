Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
appDir = fso.GetParentFolderName(WScript.ScriptFullName) & "\app"
shell.CurrentDirectory = appDir
shell.Run "node scripts\run-electron.js", 0, False
