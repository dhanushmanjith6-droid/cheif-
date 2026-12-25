' Windowless one-click launcher for Chief v3.0 (Ultron Neural Orb + Holographic HUD)
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = root
pyw = root & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(pyw) Then
    sh.Run """" & pyw & """ """ & root & "\chief.py""", 0, False
Else
    sh.Run "cmd /c """ & root & "\chief.bat""", 0, False
End If
