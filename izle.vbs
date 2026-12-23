' izle.ps1'i pencere acmadan calistirir (Gorev Zamanlayici her dakika bunu cagirir).
Set kabuk = CreateObject("WScript.Shell")
klasor = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
kabuk.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & klasor & "\izle.ps1""", 0, False
