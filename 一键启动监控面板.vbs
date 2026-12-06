' Auto-Factory silent Web Monitor Panel launcher (no console window, single-instance, auto-exit on browser close)
Option Explicit

Dim fso, shell, env, scriptDir, panelScript, extraArgs, i, candidates, exe, cmd, launched
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
panelScript = fso.BuildPath(scriptDir, "panel_server.py")

If Not fso.FileExists(panelScript) Then
    MsgBox "panel_server.py not found in: " & scriptDir, vbCritical, "Auto-Factory"
    WScript.Quit 1
End If

Set env = shell.Environment("Process")
env("PYTHONUTF8") = "1"
env("PYTHONIOENCODING") = "utf-8"
shell.CurrentDirectory = scriptDir

extraArgs = ""
For i = 0 To WScript.Arguments.Count - 1
    extraArgs = extraArgs & " """ & Replace(WScript.Arguments(i), """", """""") & """"
Next

candidates = Array("pythonw.exe", "pyw.exe -3", "python.exe", "py.exe -3")
launched = False

For Each exe In candidates
    cmd = exe & " """ & panelScript & """ --auto-exit-on-close --headless-log" & extraArgs
    On Error Resume Next
    Err.Clear
    shell.Run cmd, 0, False
    If Err.Number = 0 Then
        launched = True
        On Error GoTo 0
        Exit For
    End If
    On Error GoTo 0
Next

If Not launched Then
    MsgBox "Failed to launch Python (pythonw.exe / python.exe not found in PATH).", vbCritical, "Auto-Factory"
    WScript.Quit 1
End If
