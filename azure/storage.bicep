// ---------------------------------------------------------------------------
// Opslag van FinKennis: het storage account met de shares voor de uploads en de
// databasebackups, en de identity waarmee Container Apps die shares mount.
//
// Los van main.bicep, omdat de pipeline hierna eerst de identity op het
// Container Apps-environment zet en de mounts registreert. Dat environment is
// van meer apps; vanuit Bicep zouden we het in zijn geheel moeten beschrijven.
// ---------------------------------------------------------------------------

@description('Locatie van alle resources.')
param location string = resourceGroup().location

@description('Omgevingsachtervoegsel in de namen, bijvoorbeeld inno-d.')
param environmentName string

@description('Storage account. Globaal uniek, 3-24 kleine letters en cijfers.')
param storageAccountName string

@description('''Toegang met de accountsleutel. Staat nog aan om terug te kunnen naar de oude
mounts; de apps zelf gebruiken filesIdentity. Zet op false als de overstap goed draait.''')
param allowSharedKeyAccess bool = true

@description('Dagen dat een verwijderde share in de prullenbak van het storage account blijft.')
param shareSoftDeleteDays int = 14

resource storage 'Microsoft.Storage/storageAccounts@2025-01-01' = {
  name: storageAccountName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowSharedKeyAccess: allowSharedKeyAccess
    // Mounten met een managed identity (preview, 12-2026).
    azureFilesIdentityBasedAuthentication: {
      directoryServiceOptions: 'None'
      smbOAuthSettings: { isSmbOAuthEnabled: true }
    }
  }
}

resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    // Een per ongeluk verwijderde share (uploads of backups) is zo nog terug te halen.
    shareDeleteRetentionPolicy: { enabled: true, days: shareSoftDeleteDays }
  }
}

resource uploadsShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: fileService
  name: 'finkennis-uploads'
  properties: { shareQuota: 32 }
}

resource backupShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: fileService
  name: 'finkennis-pgbackup'
  properties: { shareQuota: 64 }
}

// Eigen identity, los van id-finkennis-*: hij komt op het environment te staan, en
// de backend zelf krijgt zo geen beheerrechten op de bestanden.
resource filesIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-finkennis-files-${environmentName}'
  location: location
}

resource filesRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, filesIdentity.id, 'smb-mi-admin')
  scope: storage
  properties: {
    principalId: filesIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'a235d3ee-5935-4cfb-8cc5-a3303ad5995e') // Storage File Data SMB MI Admin
  }
}

output filesIdentityId string = filesIdentity.id
