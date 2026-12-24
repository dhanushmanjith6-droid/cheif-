' Windowless launcher for Chief: runs compiled native WPF ChiefShell.exe (zero console),
' falling back to pythonw.exe chief.py if ChiefShell.exe has not been built yet.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = root

nativeExe = root & "\app_win\bin\Release\net10.0-windows\ChiefShell.exe"
venvPyw   = root & "\.venv\Scripts\pythonw.exe"

If fso.FileExists(nativeExe) Then
    sh.Run """" & nativeExe & """", 1, False
ElseIf fso.FileExists(venvPyw) Then
    sh.Run """" & venvPyw & """ """ & root & "\chief.py"" --dev-console", 1, False
Else
    sh.Run "cmd /c """ & root & "\run.bat""", 0, False
End If
