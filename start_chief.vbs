' Windowless one-click / Windows-sign-in launcher for CHIEF 5.0 (Minimized Tray + Floating Orb)
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = root
extraArgs = ""
If WScript.Arguments.Count > 0 Then
    For i = 0 To WScript.Arguments.Count - 1
        extraArgs = extraArgs & " " & WScript.Arguments(i)
    Next
Else
    extraArgs = " --minimized"
End If
pyw = root & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(pyw) Then
    sh.Run """" & pyw & """ """ & root & "\chief.py""" & extraArgs, 0, False
Else
    sh.Run "cmd /c """ & root & "\chief.bat""" & extraArgs, 0, False
End If
