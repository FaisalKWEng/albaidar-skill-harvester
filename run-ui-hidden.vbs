' Albaidar UI server launcher, without a window.
' Starts the local UI server in the background (http://127.0.0.1:8746). If the server is already running, the new one exits quietly.
Option Explicit
Dim fso, sh, folder, script
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
script = folder & "\scripts\server.py"
sh.CurrentDirectory = folder
On Error Resume Next
sh.Run "pyw -3 """ & script & """", 0, False
If Err.Number <> 0 Then
  Err.Clear
  sh.Run "pythonw """ & script & """", 0, False
End If
