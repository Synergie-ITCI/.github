
/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!40101 SET NAMES utf8 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `AccountVerificationApi` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `SAId` int(20) NOT NULL,
  `ApplicantId` int(20) NOT NULL,
  `BankAccountNumber` varchar(100) NOT NULL,
  `Amount` int(10) NOT NULL,
  `InputData` text NOT NULL,
  `OutputData` text NOT NULL,
  `UniqueId` varchar(200) NOT NULL,
  `PaymentStatus` varchar(200) NOT NULL,
  `DateCreated` datetime NOT NULL,
  `SuccessDate` date DEFAULT NULL,
  `ScholarshipDisbursement` int(10) NOT NULL DEFAULT '0',
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `BankAccountNumber` (`BankAccountNumber`),
  KEY `UNIQUEID` (`UniqueId`),
  KEY `PaymentStatus` (`PaymentStatus`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Applicant` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `OldApplicantId` int(20) NOT NULL DEFAULT '0',
  `ApplicantId` varchar(200) NOT NULL,
  `PhoneNumber` varchar(100) DEFAULT NULL,
  `DOB` date DEFAULT NULL,
  `AadharCardNumber` varchar(50) DEFAULT NULL,
  `TypeofAssociation` varchar(100) DEFAULT NULL,
  `Email` varchar(100) NOT NULL,
  `EmployeeId` varchar(100) DEFAULT NULL,
  `WhatsAppNumber` varchar(100) DEFAULT NULL,
  `LastName` varchar(100) DEFAULT NULL,
  `MiddleName` varchar(100) DEFAULT NULL,
  `FirstName` varchar(100) DEFAULT NULL,
  `Name` varchar(100) NOT NULL,
  `student_name` varchar(150) DEFAULT NULL,
  `guardian_name` varchar(150) DEFAULT NULL,
  `Age` varchar(50) DEFAULT NULL,
  `Gender` varchar(100) DEFAULT NULL,
  `Grade` varchar(50) DEFAULT NULL,
  `SchoolName` varchar(255) DEFAULT NULL,
  `SchoolPhoneNumber` varchar(20) DEFAULT NULL,
  `SchoolDistrict` varchar(255) DEFAULT NULL,
  `PrincipalName` varchar(255) DEFAULT NULL,
  `SchoolAddress` text,
  `SchoolPinCode` varchar(50) DEFAULT NULL,
  `ParentAddress` text,
  `SynergieValvoline` varchar(100) DEFAULT NULL,
  `CorporateApproval` varchar(20) NOT NULL DEFAULT 'No',
  `LoginOtp` varchar(20) NOT NULL DEFAULT '0',
  `AdminAction` varchar(50) NOT NULL DEFAULT 'No',
  `DisbursementStatus` varchar(50) NOT NULL DEFAULT 'No',
  `Recommendation` varchar(100) NOT NULL DEFAULT 'No',
  `SynergieEmpId` int(10) NOT NULL DEFAULT '0',
  `AccountNumber` varchar(20) NOT NULL DEFAULT '0',
  `AccountUpdate` int(10) NOT NULL DEFAULT '1',
  `EnrollmentDocument2023-24` varchar(100) DEFAULT NULL,
  `EnrollmentDocument2024-25` varchar(100) DEFAULT NULL,
  `Year` varchar(50) DEFAULT '2025',
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `State` int(10) NOT NULL,
  `District` varchar(50) NOT NULL,
  `FatherName` varchar(100) NOT NULL,
  `MotherName` varchar(100) NOT NULL,
  `GuardianName` varchar(100) NOT NULL,
  `DL` varchar(200) DEFAULT NULL,
  `ReferredBy` varchar(50) DEFAULT NULL,
  `ReferredByOther` varchar(200) DEFAULT NULL,
  `OnboardingType` varchar(255) DEFAULT NULL,
  `IsDuplicate` enum('1','0') NOT NULL DEFAULT '1' COMMENT '''1''=>Duplicate, ''0''=>Non Duplicate',
  `VerificationAmountCredited` varchar(20) NOT NULL DEFAULT 'No Action',
  `ProfessionApproval` varchar(100) DEFAULT NULL,
  `Phase` int(10) NOT NULL DEFAULT '0',
  `StudentAddress` text,
  `AssociationwithHCL` varchar(100) DEFAULT NULL,
  `HCLsupportedName` varchar(255) DEFAULT NULL,
  `HCLsupportedContact` varchar(255) DEFAULT NULL,
  `HouseholdType` varchar(100) DEFAULT NULL,
  `HouseholdOther` varchar(255) DEFAULT NULL,
  `SpeciallyAbled` varchar(50) DEFAULT NULL,
  `Stream` varchar(50) DEFAULT NULL,
  `Board` varchar(200) DEFAULT NULL,
  `Percentage_CGPA` varchar(100) DEFAULT NULL,
  `Percentage_CGPA2` varchar(100) DEFAULT NULL,
  `FatherOccupation` varchar(200) DEFAULT NULL,
  `FatherContact` varchar(50) DEFAULT NULL,
  `MotherOccupation` varchar(200) DEFAULT NULL,
  `MotherContact` varchar(50) DEFAULT NULL,
  `AnnualFamilyIncome` varchar(200) DEFAULT NULL,
  `PermanentAddress` text,
  `AcademicAchievements` varchar(255) DEFAULT NULL,
  `CulturalAchievements` varchar(255) DEFAULT NULL,
  `Whydoyoudeservethisscholarship` text,
  `Howwillthisscholarshiphelpyou` text,
  `CareerAspirations` varchar(100) DEFAULT NULL,
  `CareerAspirationsOther` varchar(100) DEFAULT NULL,
  `ReceivingOtherFinancialSupport` varchar(200) DEFAULT NULL,
  `FinancialSupportYes` varchar(200) DEFAULT NULL,
  `consent` varchar(50) DEFAULT NULL,
  `IncomeCertificate` varchar(100) DEFAULT NULL,
  `EducationalExpensesReceipts` varchar(100) DEFAULT NULL,
  `HCLScholar` varchar(100) DEFAULT NULL,
  `ScholarType` varchar(50) DEFAULT NULL,
  `FamilyState` int(10) DEFAULT NULL,
  `FamilyDistrict` varchar(100) DEFAULT NULL,
  `CareerCounseling` varchar(50) DEFAULT NULL,
  `Course` varchar(50) DEFAULT NULL,
  `CourseOther` varchar(255) DEFAULT NULL,
  `HaveyoureceivedHCLMyScholar` varchar(50) DEFAULT NULL,
  `IfYesReceivedHCLMyScholar` varchar(50) DEFAULT NULL,
  `Percentage_CGPA_2025` varchar(100) DEFAULT NULL,
  `Percentage_CGPA2_2025` varchar(100) DEFAULT NULL,
  `EducationalExpensesReceipts_2025` varchar(100) DEFAULT NULL,
  `SupportWard` varchar(100) DEFAULT NULL,
  `NameofNGO` varchar(255) DEFAULT NULL,
  `NGOAddress` varchar(255) DEFAULT NULL,
  `NGOContactPerson` varchar(200) DEFAULT NULL,
  `NGOPhoneNumber` varchar(50) DEFAULT NULL,
  `NameHCLTechEmployee` varchar(200) DEFAULT NULL,
  `EmailHCLTechEmployee` varchar(200) DEFAULT NULL,
  `IdHCLTechEmployee` varchar(100) DEFAULT NULL,
  `PhoneHCLTechEmployee` varchar(50) DEFAULT NULL,
  `SupportWardStaff` varchar(50) DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `State` (`State`),
  KEY `Phase` (`Phase`),
  KEY `DateCreated` (`DateCreated`),
  KEY `OnboardingType` (`OnboardingType`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantAccount` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `AccountName` varchar(100) DEFAULT NULL,
  `AccountNumber` varchar(100) DEFAULT NULL,
  `BankName` varchar(100) DEFAULT NULL,
  `IFSCCode` varchar(100) DEFAULT NULL,
  `Document` varchar(500) DEFAULT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  CONSTRAINT `ApplicantAccount_ibfk_1` FOREIGN KEY (`ApplicantId`) REFERENCES `Applicant` (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantAmazon` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` varchar(200) NOT NULL,
  `EmployeeId` varchar(100) DEFAULT NULL,
  `WhatsAppNumber` varchar(100) DEFAULT NULL,
  `LastName` varchar(100) DEFAULT NULL,
  `MiddleName` varchar(100) DEFAULT NULL,
  `FirstName` varchar(100) DEFAULT NULL,
  `Name` varchar(100) NOT NULL,
  `AadharCardNumber` varchar(50) DEFAULT NULL,
  `Age` varchar(50) DEFAULT NULL,
  `PhoneNumber` varchar(100) DEFAULT NULL,
  `AlternatePhoneNumber` varchar(50) DEFAULT NULL,
  `DOB` date DEFAULT NULL,
  `Gender` varchar(100) DEFAULT NULL,
  `SynergieValvoline` varchar(100) DEFAULT NULL,
  `CorporateApproval` varchar(20) NOT NULL DEFAULT 'No',
  `LoginOtp` varchar(20) NOT NULL DEFAULT '0',
  `AdminAction` varchar(50) NOT NULL DEFAULT 'No',
  `DisbursementStatus` varchar(50) NOT NULL DEFAULT 'No',
  `Recommendation` varchar(100) NOT NULL DEFAULT 'No',
  `SynergieEmpId` int(10) NOT NULL DEFAULT '0',
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `Email` varchar(100) NOT NULL,
  `FatherName` varchar(100) NOT NULL,
  `MotherName` varchar(100) NOT NULL,
  `GuardianName` varchar(100) NOT NULL,
  `IsDuplicate` enum('1','0') NOT NULL DEFAULT '1' COMMENT '''1''=>Duplicate, ''0''=>Non Duplicate',
  `VerificationAmountCredited` varchar(20) NOT NULL DEFAULT 'No Action',
  `ProfessionApproval` varchar(100) DEFAULT NULL,
  `Phase` int(10) NOT NULL DEFAULT '0',
  `HouseholdType` varchar(100) DEFAULT NULL,
  `SpeciallyAbled` varchar(50) DEFAULT NULL,
  `SchoolName` varchar(255) DEFAULT NULL,
  `SchoolType` varchar(100) DEFAULT NULL,
  `Grade` varchar(100) DEFAULT NULL,
  `Stream` varchar(100) DEFAULT NULL,
  `Board` varchar(255) DEFAULT NULL,
  `Percentage_CGPA` varchar(100) DEFAULT NULL,
  `Percentage_CGPA2` varchar(100) DEFAULT NULL,
  `SchoolState` int(10) DEFAULT NULL,
  `SchoolDistrict` varchar(50) DEFAULT NULL,
  `DoesYourParentWorkAtAmazon` varchar(100) DEFAULT NULL,
  `WhoWorkAtAmazon` varchar(100) DEFAULT NULL,
  `WhichMilesParentBelongs` varchar(50) DEFAULT NULL,
  `SiteStation` varchar(100) DEFAULT NULL,
  `zone` varchar(50) DEFAULT NULL,
  `ParentIdType` varchar(100) DEFAULT NULL,
  `ParentId` varchar(100) DEFAULT NULL,
  `ConatctNumberWithAmzanon` varchar(50) DEFAULT NULL,
  `AnnualIncome` varchar(100) DEFAULT NULL,
  `Address` varchar(255) DEFAULT NULL,
  `State` int(10) DEFAULT NULL,
  `District` varchar(100) DEFAULT NULL,
  `AmazonVolunteers` varchar(50) DEFAULT NULL,
  `ConnectWithYou` varchar(100) DEFAULT NULL,
  `PinCodes` varchar(50) DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `State` (`SchoolState`),
  KEY `Phase` (`Phase`),
  KEY `DateCreated` (`DateCreated`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantBankAccount` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `AccountType` varchar(50) DEFAULT NULL,
  `AccountName` varchar(100) DEFAULT NULL,
  `AccountNumber` varchar(100) DEFAULT NULL,
  `BankName` varchar(100) DEFAULT NULL,
  `IFSCCode` varchar(100) DEFAULT NULL,
  `Document` varchar(500) DEFAULT NULL,
  `DateCreated` datetime NOT NULL,
  `LastOpended` datetime DEFAULT NULL,
  `NgoNameBank` varchar(255) DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantCallStatus` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `UserId` int(20) NOT NULL,
  `CallStatus` varchar(100) DEFAULT NULL,
  `VerificationStatus` varchar(100) DEFAULT NULL,
  `Comment` varchar(300) DEFAULT NULL,
  `ApplicantId` int(20) DEFAULT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `VerificationStatus` (`VerificationStatus`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantDateValidation` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `IsLocked` int(20) NOT NULL DEFAULT '0',
  `ApplicantId` int(20) NOT NULL,
  `Relationship` varchar(50) DEFAULT NULL,
  `NameOnAadharCard` varchar(200) DEFAULT NULL,
  `AadharCardNumber` varchar(100) NOT NULL DEFAULT '0',
  `AadharCardNumberDocumentId` int(20) NOT NULL DEFAULT '0',
  `RelationStudentAadharCard` varchar(100) DEFAULT NULL,
  `NameParentOnAadharCard` varchar(200) DEFAULT NULL,
  `AadharCardNumberValidated` varchar(20) NOT NULL DEFAULT 'No' COMMENT 'Yes=Validated, Reject=Not Validated',
  `AadharCardNumberValidatedComment` text,
  `DrivingLicenceNumber` varchar(200) DEFAULT NULL,
  `DrivingLicenceNumberDOB` varchar(50) DEFAULT NULL,
  `DrivingLicenseDocumentId` int(20) NOT NULL DEFAULT '0',
  `DrivingLicenseDocumentValidated` varchar(50) NOT NULL DEFAULT 'No' COMMENT 'Yes=Validated, Reject=Not Validated',
  `DrivingLicenseDocumentValidatedComment` text,
  `DrivingLicenceHolderName` varchar(200) DEFAULT NULL,
  `DocumentRelationshipEstablishes` varchar(150) DEFAULT NULL,
  `PercentageMarks` decimal(10,2) DEFAULT NULL,
  `DOB` varchar(20) DEFAULT NULL,
  `District` varchar(100) DEFAULT NULL,
  `ApplicantAccountId` int(50) NOT NULL DEFAULT '0',
  `AccountNumber` varchar(200) DEFAULT NULL,
  `AccountHolderName` varchar(200) DEFAULT NULL,
  `AccountHolderRelationship` varchar(100) DEFAULT NULL,
  `ApplicantAccountValidated` varchar(50) NOT NULL DEFAULT 'No' COMMENT 'Yes=Validated, Reject=Not Validated',
  `ApplicantAccountValidatedComment` text,
  `MarkAsUnique` varchar(20) NOT NULL DEFAULT 'No' COMMENT 'Yes=Unique records, Reject=Applicant Rejected',
  `MarkAsUniqueComment` text,
  `AddedBy` int(20) NOT NULL,
  `DateCreated` datetime NOT NULL,
  `Year` int(10) NOT NULL DEFAULT '2025',
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `DrivingLicenseDocumentValidated` (`DrivingLicenseDocumentValidated`),
  KEY `ApplicantAccountValidated` (`ApplicantAccountValidated`),
  KEY `ApplicantAccountId` (`ApplicantAccountId`),
  KEY `DrivingLicenseDocumentId` (`DrivingLicenseDocumentId`),
  KEY `Year` (`Year`),
  KEY `MarkAsUnique` (`MarkAsUnique`),
  KEY `AadharCardNumber` (`AadharCardNumber`),
  KEY `AadharCardNumberValidated` (`AadharCardNumberValidated`),
  KEY `DrivingLicenceNumber` (`DrivingLicenceNumber`),
  KEY `DOB` (`DOB`),
  KEY `District` (`District`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantDisbursement` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `ScholarshipStatus` varchar(100) NOT NULL,
  `DisburseAmount` varchar(100) NOT NULL,
  `Purpose` text NOT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantDocument` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `RequestedAmount` decimal(10,2) NOT NULL DEFAULT '0.00',
  `DocumentName` varchar(200) DEFAULT NULL,
  `DocumentType` varchar(200) NOT NULL,
  `FilePath` varchar(255) NOT NULL,
  `AwsFilePath` varchar(400) DEFAULT NULL,
  `Marks` varchar(100) DEFAULT NULL,
  `Status` varchar(50) NOT NULL DEFAULT 'Under Review',
  `DateCreated` datetime NOT NULL,
  `LastOpended` datetime DEFAULT NULL,
  `DocumentNotes` text,
  `ClientStatus` varchar(200) DEFAULT NULL,
  `ClientNotes` text,
  PRIMARY KEY (`Id`),
  KEY `DateCreated` (`DateCreated`),
  KEY `ApplicantId` (`ApplicantId`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantInterviewer` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `InterviewerId1` int(11) DEFAULT NULL,
  `InterviewerId2` int(11) DEFAULT NULL,
  `InterviewerId3` int(11) DEFAULT NULL,
  `InterviewerId4` int(11) DEFAULT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantLog` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `Name` varchar(100) NOT NULL,
  `Age` varchar(50) DEFAULT NULL,
  `DOB` date DEFAULT NULL,
  `Gender` varchar(100) DEFAULT NULL,
  `Grade` varchar(50) DEFAULT NULL,
  `PreviousMarksObtained` varchar(100) DEFAULT NULL,
  `SchoolName` varchar(255) DEFAULT NULL,
  `SchoolDistrict` varchar(255) DEFAULT NULL,
  `PrincipalName` varchar(255) DEFAULT NULL,
  `SchoolAddress` text,
  `ParentName` varchar(100) DEFAULT NULL,
  `PhoneNumber` varchar(100) DEFAULT NULL,
  `RelationWithStudent` varchar(100) DEFAULT NULL,
  `ParentAddress` text,
  `ProfessionParent` varchar(100) DEFAULT NULL,
  `OtherProfession` varchar(255) DEFAULT NULL,
  `MarksSheet` varchar(500) DEFAULT NULL,
  `HMVLicense` varchar(500) DEFAULT NULL,
  `EmploymentForm` varchar(500) DEFAULT NULL,
  `IncomeForm` varchar(500) DEFAULT NULL,
  `NotGuarantee` varchar(100) DEFAULT NULL,
  `DocumentsGenuine` varchar(100) DEFAULT NULL,
  `SynergieValvoline` varchar(100) DEFAULT NULL,
  `Obligation` varchar(100) DEFAULT NULL,
  `ScholarshipTill` varchar(100) DEFAULT NULL,
  `ValvolineCummins` varchar(100) DEFAULT NULL,
  `CorporateApproval` varchar(20) NOT NULL DEFAULT 'No',
  `LoginOtp` varchar(20) NOT NULL DEFAULT '0',
  `DateCreated` datetime NOT NULL,
  `Email` varchar(100) NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantMentor` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `CorporateId` int(11) NOT NULL,
  `MentorId` int(11) NOT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantReportLog` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(20) NOT NULL,
  `Scholarship202021` varchar(50) DEFAULT NULL,
  `Scholarship202122` varchar(50) DEFAULT NULL,
  `Scholarship202223` varchar(50) DEFAULT NULL,
  `Scholarship202324` varchar(50) DEFAULT NULL,
  `NumberOfInterviewScheduled2023` int(20) NOT NULL DEFAULT '0',
  `InterviewCompletionDate` date DEFAULT NULL,
  `MentoringStatus` varchar(100) DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`)
) ENGINE=MyISAM DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantState` (
  `ApplicantId` int(11) NOT NULL,
  `StateId` int(11) NOT NULL,
  PRIMARY KEY (`ApplicantId`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantStatusEmployeeLog` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `EmpId` int(20) NOT NULL,
  `UnderReview` int(20) NOT NULL,
  `Resubmit` int(20) NOT NULL,
  `Resubmitted` int(20) NOT NULL,
  `Reject` int(20) NOT NULL,
  `Approved` int(20) NOT NULL,
  `ApprovedForInterview` int(20) NOT NULL,
  `InterviewedNotScored` int(20) NOT NULL,
  `InterviewedScored` int(20) NOT NULL,
  `InterviewedRejected` int(20) NOT NULL,
  `DisbursementManagementApproval` int(20) NOT NULL DEFAULT '0',
  `AccountAwaited` int(20) NOT NULL,
  `Recipient` int(20) NOT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantStatusLog` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(10) NOT NULL,
  `Status` varchar(400) NOT NULL,
  `Comment` text NOT NULL,
  `DateCreated` datetime NOT NULL,
  `UserId` int(10) NOT NULL DEFAULT '0',
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApplicantVerificationApiResponse` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) DEFAULT NULL,
  `ApiType` varchar(255) DEFAULT NULL,
  `RequestId` varchar(255) DEFAULT NULL,
  `Response` text,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ApprovedApplicant` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `InterviewerV` int(11) NOT NULL DEFAULT '0',
  `InterviewerNameV` varchar(100) DEFAULT NULL,
  `InterviewerS` int(11) NOT NULL DEFAULT '0',
  `Status` varchar(100) DEFAULT 'Under Review',
  `VerificationStatus` varchar(50) DEFAULT NULL,
  `StatusUpdateId` int(11) DEFAULT NULL,
  `StatusDate` date DEFAULT NULL,
  `Marks` int(10) DEFAULT '0',
  `MarksScore` int(10) DEFAULT '0',
  `TotalScore` decimal(10,2) DEFAULT '0.00',
  `InterviewsMarks` decimal(10,2) DEFAULT '0.00',
  `InterviewScore` decimal(10,2) DEFAULT '0.00',
  `ObtainedMarks` int(10) DEFAULT '0',
  `TotalMarks` int(10) DEFAULT '0',
  `MarksType` varchar(100) DEFAULT NULL,
  `Comment` text,
  `KitStatus` varchar(100) DEFAULT 'No',
  `InterviewDate` date DEFAULT NULL,
  `StartTime` varchar(20) DEFAULT NULL,
  `CallDuration` int(10) DEFAULT '0',
  `ZoomId` varchar(100) DEFAULT NULL,
  `HostLink` text,
  `JoinLink` text,
  `ApplicantJoinLink` text,
  `InterviewerVJoinLink` text,
  `InterviewStatus` varchar(50) DEFAULT 'Pending',
  `InterviewDisabled` int(10) DEFAULT '0',
  `SessionStatus` varchar(100) DEFAULT NULL,
  `VSessionStatus` varchar(100) DEFAULT NULL,
  `VCancelReason` text,
  `CancelReason` varchar(200) DEFAULT NULL,
  `InterviewDateUpdated` int(20) NOT NULL DEFAULT '0',
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `InterviewerV` (`InterviewerV`),
  KEY `InterviewerS` (`InterviewerS`),
  KEY `InterviewDate` (`InterviewDate`),
  KEY `Status` (`Status`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `AssignmentLog` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(20) NOT NULL,
  `SynergieEmpId` int(20) NOT NULL,
  `UserId` int(20) NOT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Corporate` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `FirstName` varchar(100) NOT NULL,
  `LastName` varchar(100) NOT NULL,
  `Email` varchar(100) NOT NULL,
  `Phone` varchar(50) NOT NULL,
  `Address` text NOT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataAadharCard` (
  `Id` bigint(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) NOT NULL,
  `DocumentId` bigint(20) NOT NULL,
  `NameOnAadhar` varchar(200) NOT NULL,
  `AadharDob` date NOT NULL,
  `AadharState` varchar(50) NOT NULL,
  `AadharDistrict` varchar(50) NOT NULL,
  `ParentNameAadhar` varchar(100) NOT NULL,
  `RelationOnAadhar` varchar(50) NOT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `Userid` bigint(20) NOT NULL,
  `AadharCardNumberValidated` varchar(20) NOT NULL DEFAULT 'No' COMMENT 'Yes=Validated, Reject=Not Validated',
  `AadharCardNumberValidatedComment` varchar(255) DEFAULT NULL,
  `Gender` varchar(100) DEFAULT NULL,
  `Region` varchar(100) DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `DocumentId` (`DocumentId`),
  KEY `Userid` (`Userid`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataBills` (
  `Id` bigint(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) NOT NULL,
  `DocumentId` bigint(20) NOT NULL,
  `DateOfBill` date NOT NULL,
  `BillAmount` decimal(10,2) NOT NULL,
  `ApprovedAmount` decimal(10,2) NOT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `Userid` bigint(20) NOT NULL,
  `ScholarshipId` bigint(20) NOT NULL DEFAULT '0',
  `IsApproved` int(10) NOT NULL DEFAULT '0',
  `ApprovedBy` int(10) NOT NULL DEFAULT '0',
  `SessionMentioned` varchar(100) DEFAULT NULL,
  `NameOfOnDocument` varchar(200) DEFAULT NULL,
  `NameOnInstitution` varchar(200) DEFAULT NULL,
  `TypeOfReceipt` varchar(100) DEFAULT NULL,
  `TypeOfReceiptOther` varchar(200) DEFAULT NULL,
  `Status` varchar(20) NOT NULL DEFAULT 'Pending',
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataDecalarationReferenceNGO` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) DEFAULT NULL,
  `DocumentId` bigint(20) DEFAULT NULL,
  `NameofNGO` varchar(255) DEFAULT NULL,
  `DateCreated` datetime DEFAULT CURRENT_TIMESTAMP,
  `Userid` int(11) DEFAULT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataEnrollmentDocument` (
  `Id` bigint(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) NOT NULL,
  `DocumentId` bigint(20) NOT NULL,
  `Grade` varchar(100) DEFAULT NULL,
  `GradeAssessmentYear` varchar(20) NOT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `Userid` bigint(20) NOT NULL,
  `NameofInstitution` varchar(200) DEFAULT NULL,
  `State` varchar(100) DEFAULT NULL,
  `District` varchar(100) DEFAULT NULL,
  `GradeStream` varchar(100) DEFAULT NULL,
  `StreamOther` varchar(100) DEFAULT NULL,
  `PassedDropedOut` varchar(100) DEFAULT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataHCLEmployeeId` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) DEFAULT NULL,
  `DocumentId` bigint(20) DEFAULT NULL,
  `RelationshipWithParent` varchar(100) DEFAULT NULL,
  `NameOfVendor` varchar(200) DEFAULT NULL,
  `DateCreated` datetime DEFAULT CURRENT_TIMESTAMP,
  `Userid` bigint(11) DEFAULT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataHMVLicense` (
  `Id` bigint(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) NOT NULL,
  `DocumentId` bigint(20) NOT NULL,
  `NameOnDL` varchar(100) NOT NULL,
  `DLNumber` varchar(100) NOT NULL,
  `DrivingLicenceNumberDOB` varchar(50) DEFAULT NULL,
  `DocumentCategory` varchar(50) NOT NULL,
  `DLValidity` date NOT NULL,
  `RelationWithDLOwner` varchar(20) DEFAULT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `Userid` bigint(20) NOT NULL,
  `DrivingLicenseDocumentValidated` varchar(20) NOT NULL DEFAULT 'No' COMMENT 'Yes=Validated, Reject=Not Validated',
  `DrivingLicenseDocumentValidatedComment` varchar(255) DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `DocumentId` (`DocumentId`),
  KEY `Userid` (`Userid`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataIncomeCertificate` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) DEFAULT NULL,
  `DocumentId` bigint(20) DEFAULT NULL,
  `RelationshipWithParent` varchar(100) DEFAULT NULL,
  `Amount1` decimal(10,2) DEFAULT NULL,
  `Amount` varchar(200) DEFAULT NULL,
  `DateOfIssue` date DEFAULT NULL,
  `DateCreated` datetime DEFAULT CURRENT_TIMESTAMP,
  `Userid` int(11) DEFAULT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataMarkAsUnique` (
  `Id` bigint(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) NOT NULL,
  `MarkAsUnique` varchar(20) NOT NULL DEFAULT 'No' COMMENT 'Yes=Unique records, Reject=Applicant Rejected',
  `MarkAsUniqueComment` text,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `Userid` bigint(20) NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataMarksSheet` (
  `Id` bigint(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) NOT NULL,
  `DocumentId` bigint(20) NOT NULL,
  `ParentMarks` decimal(10,2) NOT NULL,
  `AssessmentYear` varchar(20) DEFAULT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `Userid` bigint(20) NOT NULL,
  `NameOfOnDocument` varchar(50) DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DataPassbookCopy` (
  `Id` bigint(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) NOT NULL,
  `DocumentId` bigint(20) NOT NULL,
  `NameAccountHolder` varchar(100) NOT NULL,
  `AccountOwner` varchar(100) NOT NULL,
  `AccountNumber` varchar(30) NOT NULL,
  `IFSCCode` varchar(50) NOT NULL,
  `RelationWithAccountOwner` varchar(20) DEFAULT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `Userid` bigint(20) NOT NULL,
  `ApplicantAccountValidated` varchar(20) NOT NULL DEFAULT 'No' COMMENT 'Yes=Validated, Reject=Not Validated',
  `ApplicantAccountValidatedComment` varchar(255) DEFAULT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Disbursement2023` (
  `Id` int(11) NOT NULL DEFAULT '0',
  `Name` varchar(100) NOT NULL,
  `Gender` varchar(100) DEFAULT NULL,
  `Grade` varchar(50) DEFAULT NULL,
  `ApplicantId` int(11) DEFAULT NULL,
  `Year` varchar(50) DEFAULT '2021',
  `Quater` int(10) NOT NULL,
  `ApprovedSchoolFee` decimal(10,2) DEFAULT '0.00',
  `ApprovedUniform` decimal(10,2) DEFAULT '0.00',
  `ApprovedStationery` decimal(10,2) DEFAULT '0.00',
  `TotalAmount` decimal(20,2) NOT NULL DEFAULT '0.00',
  `DisbursementStatus` varchar(50) DEFAULT 'No',
  `DisbursementDate` date DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `District` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `DistrictName` varchar(100) NOT NULL,
  `StateId` int(11) DEFAULT NULL,
  `DistrictDescription` text NOT NULL,
  `DistrictStatus` varchar(10) NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `DuplicateApplicantLog` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) DEFAULT NULL,
  `Name` varchar(200) DEFAULT NULL,
  `DuplicateWith` int(11) DEFAULT NULL,
  `DuplicateName` longtext,
  `DuplicatePhoneNumber` longtext,
  `DuplicateFatherName` longtext,
  `DuplicateMotherName` longtext,
  `DuplicateGuardianName` longtext,
  `DuplicateAccountNumber` longtext,
  `DuplicateDL` longtext NOT NULL,
  `Status` varchar(50) DEFAULT NULL,
  `UserId` int(11) DEFAULT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Feedback` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `TrainingId` int(11) DEFAULT NULL,
  `ApplicantId` int(11) DEFAULT NULL,
  `InterviewerId` int(11) DEFAULT NULL,
  `Marks` text,
  `Remarks` text,
  `Recommended` varchar(20) DEFAULT 'No',
  `Reject` varchar(20) DEFAULT 'No',
  `IsConsidered` int(10) DEFAULT '0',
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `TrainingId` (`TrainingId`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `InterviewerId` (`InterviewerId`),
  KEY `Reject` (`Reject`),
  KEY `Recommended` (`Recommended`),
  KEY `IsConsidered` (`IsConsidered`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ITIGradeUpdate` (
  `ApplicantId` int(11) NOT NULL,
  `Grade` varchar(30) NOT NULL,
  PRIMARY KEY (`ApplicantId`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `InterviewLog` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) DEFAULT NULL,
  `InterviewerV` int(11) DEFAULT NULL,
  `InterviewerS` int(11) DEFAULT NULL,
  `InterviewDate` date DEFAULT NULL,
  `ZoomId` varchar(100) DEFAULT NULL,
  `HostLink` text,
  `JoinLink` text,
  `ApplicantJoinLink` text,
  `InterviewerVJoinLink` text,
  `InterviewStatus` varchar(50) DEFAULT NULL,
  `SessionStatus` varchar(100) DEFAULT NULL,
  `CancelReason` varchar(200) DEFAULT NULL,
  `DateCreated` datetime DEFAULT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `InterviewLogManual` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `Date` date NOT NULL,
  `InterviewDate` date DEFAULT NULL,
  `ApplicantId` int(10) DEFAULT NULL,
  `Reason` varchar(250) DEFAULT NULL,
  `SessionStatus` varchar(200) NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Interviewer` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `UserGroupId` int(11) DEFAULT '5',
  `CorporateId` int(11) DEFAULT '0',
  `FirstName` varchar(100) DEFAULT NULL,
  `LastName` varchar(100) DEFAULT NULL,
  `Email` varchar(100) DEFAULT NULL,
  `Password` varchar(100) DEFAULT NULL,
  `Phone` varchar(50) DEFAULT NULL,
  `Department` varchar(255) DEFAULT NULL,
  `ReportingManager` varchar(200) DEFAULT NULL,
  `Designation` varchar(255) DEFAULT NULL,
  `Type` varchar(100) DEFAULT NULL,
  `IsPassUpdated` int(10) DEFAULT '1',
  `EmailVerification` int(10) NOT NULL DEFAULT '0',
  `EmailCode` varchar(200) DEFAULT NULL,
  `Status` int(10) NOT NULL DEFAULT '1',
  `ProjectZone` varchar(100) DEFAULT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `ProjectZone` (`ProjectZone`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `KitDistributed` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `Status` varchar(100) NOT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `MarksYear` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `Year` varchar(50) DEFAULT '2025',
  `Marks` int(10) DEFAULT NULL,
  `MarksType` varchar(100) DEFAULT NULL,
  `ObtainedMarks` int(10) DEFAULT NULL,
  `TotalMarks` int(10) DEFAULT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `Year` (`Year`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `MentorSession` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `CorporateId` int(11) DEFAULT NULL,
  `Mentor1Id` int(11) DEFAULT NULL,
  `Mentor2Id` int(11) DEFAULT NULL,
  `InterviewDate` date DEFAULT NULL,
  `StartTime` varchar(10) DEFAULT NULL,
  `EndTime` varchar(10) DEFAULT NULL,
  `Duration` varchar(100) DEFAULT NULL,
  `ZoomId` varchar(100) DEFAULT NULL,
  `HostLink` varchar(255) DEFAULT NULL,
  `JoinLink` varchar(255) DEFAULT NULL,
  `TrainingStatus` varchar(10) DEFAULT NULL,
  `CancelReason` varchar(255) DEFAULT NULL,
  `DateCreated` datetime DEFAULT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `MentorTraining` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL DEFAULT '0',
  `MentorId` int(11) NOT NULL,
  `MenterVId` int(11) NOT NULL DEFAULT '0',
  `SoftSkillsTrainerId` int(11) NOT NULL DEFAULT '0',
  `SessionType` varchar(50) NOT NULL DEFAULT 'Mentoring',
  `InterviewDate` date DEFAULT NULL,
  `StartTime` varchar(10) DEFAULT NULL,
  `EndTime` varchar(10) DEFAULT NULL,
  `Duration` varchar(100) DEFAULT '0',
  `ZoomId` varchar(100) DEFAULT NULL,
  `HostLink` text,
  `JoinLink` varchar(255) DEFAULT NULL,
  `TrainingStatus` varchar(10) DEFAULT 'Pending',
  `MentorTrainingStatus` varchar(300) NOT NULL DEFAULT 'Scheduled' COMMENT 'Scheduled,Completed, Rescheduled - Mentor Absent, Reschdeuled - Applicant Absent, Rescheduled - Both Mentor and Applicant absent',
  `CancelReason` varchar(255) DEFAULT NULL,
  `IsSynced` int(10) NOT NULL DEFAULT '0',
  `ParticipantCall` int(10) NOT NULL DEFAULT '0',
  `DateCreated` datetime DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `MentorId` (`MentorId`),
  KEY `MenterVId` (`MenterVId`),
  KEY `SoftSkillsTrainerId` (`SoftSkillsTrainerId`),
  KEY `SessionType` (`SessionType`),
  KEY `InterviewDate` (`InterviewDate`),
  KEY `TrainingStatus` (`TrainingStatus`),
  KEY `MentorTrainingStatus` (`MentorTrainingStatus`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `MentorTrainingApplicant` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `MentorId` int(11) NOT NULL,
  `TrainingId` int(11) NOT NULL,
  `SessionType` varchar(50) DEFAULT NULL,
  `ApplicantId` int(11) NOT NULL,
  `IsPresent` varchar(10) NOT NULL DEFAULT 'No',
  `Comments` varchar(500) DEFAULT NULL,
  `SynergieComments` varchar(500) DEFAULT NULL,
  `PresentMarkBy` int(10) NOT NULL DEFAULT '0',
  `Status` varchar(20) NOT NULL DEFAULT 'Active',
  `JoinUrl` varchar(500) DEFAULT NULL,
  `CallDuration` int(10) NOT NULL DEFAULT '0',
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `MentorId` (`MentorId`),
  KEY `TrainingId` (`TrainingId`),
  KEY `SessionType` (`SessionType`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `IsPresent` (`IsPresent`),
  KEY `Status` (`Status`),
  KEY `CallDuration` (`CallDuration`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `MentorTrainingNotes` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `UserId` int(10) NOT NULL,
  `TrainingId` int(10) NOT NULL,
  `Notes` text NOT NULL,
  `Marks` text,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `MuskaanTransfer` (
  `ApplicantId` int(11) NOT NULL,
  `SynergieEmpId` int(11) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ParticipantCallLog` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `DriverId` int(10) NOT NULL DEFAULT '0',
  `Email` varchar(100) NOT NULL,
  `CallDuration` int(10) NOT NULL,
  `CallDurationMin` int(10) NOT NULL DEFAULT '0',
  `ZoomId` varchar(100) NOT NULL,
  `TrainingId` int(10) NOT NULL,
  `TrainingDate` date NOT NULL,
  `IsSynced` int(10) NOT NULL DEFAULT '0',
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `DriverId` (`DriverId`),
  KEY `TrainingId` (`TrainingId`)
) ENGINE=MyISAM DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `PendingApplicant` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantData` text,
  `ApplicantDocument` text,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Report2021` (
  `Id` bigint(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` bigint(20) NOT NULL,
  `Name` varchar(300) NOT NULL,
  `Gender` varchar(20) NOT NULL,
  `Amount` bigint(20) NOT NULL,
  `DisbursementDate` date DEFAULT NULL,
  `Quater` int(10) NOT NULL DEFAULT '0',
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ScholarshipAmount` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) DEFAULT NULL,
  `Year` varchar(50) DEFAULT '2025',
  `Quarter` varchar(50) DEFAULT '0',
  `SchoolFees` varchar(50) DEFAULT '0',
  `Uniform` varchar(50) DEFAULT '0',
  `Stationary` varchar(50) DEFAULT '0',
  `Status` int(10) DEFAULT '0',
  `ApprovedSchoolFee` decimal(10,2) DEFAULT '0.00',
  `ApprovedUniform` decimal(10,2) DEFAULT '0.00',
  `ApprovedStationery` decimal(10,2) DEFAULT '0.00',
  `AccountVerified` varchar(20) NOT NULL DEFAULT 'No',
  `CRReason` varchar(200) DEFAULT NULL,
  `AdminAction` varchar(50) DEFAULT 'No',
  `ApprovedDate` date DEFAULT NULL,
  `DisbursementStatus` varchar(50) DEFAULT 'No',
  `DisbursementDate` date DEFAULT NULL,
  `BankAccountId` int(10) DEFAULT '0',
  `MarkAsUnique` varchar(50) NOT NULL DEFAULT 'No',
  `MarkAsUniqueComment` varchar(255) DEFAULT NULL,
  `AccountMarkAsUnique` varchar(50) NOT NULL DEFAULT 'No',
  `AccountMarkAsUniqueComment` varchar(255) DEFAULT NULL,
  `AccountNumber` varchar(50) DEFAULT '0',
  `DateCreated` datetime NOT NULL,
  `MentorTrainingStatus` int(20) NOT NULL DEFAULT '0',
  `Certificate` varchar(20) NOT NULL DEFAULT 'No',
  `ApprovedBy` int(20) NOT NULL DEFAULT '0',
  `DevloperComment` varchar(300) DEFAULT NULL,
  `TransactionId` varchar(100) DEFAULT NULL,
  `WhatsAppTriggered` int(10) NOT NULL DEFAULT '0',
  `ApplicantConfirmation` varchar(100) DEFAULT NULL,
  `UTRNumber` varchar(150) DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `Year` (`Year`),
  KEY `DisbursementStatus` (`DisbursementStatus`),
  KEY `AdminAction` (`AdminAction`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ScholarshipDisbursalLog` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(20) NOT NULL,
  `AdminAction` varchar(200) NOT NULL,
  `Reason` text NOT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `ScholarshipDisbursementApi` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `AccVerApiId` int(20) NOT NULL,
  `SAId` int(10) NOT NULL,
  `ApplicantId` int(20) NOT NULL,
  `BankAccountNumber` varchar(100) NOT NULL,
  `Amount` int(10) NOT NULL,
  `InputData` text NOT NULL,
  `OutputData` text NOT NULL,
  `UniqueId` varchar(200) NOT NULL,
  `PaymentStatus` varchar(200) NOT NULL,
  `DateCreated` datetime NOT NULL,
  `SuccessDate` date DEFAULT NULL,
  PRIMARY KEY (`Id`),
  KEY `ApplicantId` (`ApplicantId`),
  KEY `BankAccountNumber` (`BankAccountNumber`),
  KEY `UNIQUEID` (`UniqueId`),
  KEY `PaymentStatus` (`PaymentStatus`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `SessionParticipants` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `CorporateId` int(11) NOT NULL,
  `TrainingId` int(11) NOT NULL,
  `ApplicantId` int(11) NOT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `State` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `Name` varchar(100) NOT NULL,
  `StateCode` varchar(50) DEFAULT NULL,
  `StateDescription` text NOT NULL,
  `status` varchar(10) NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `StateCode` (
  `State` varchar(19) NOT NULL,
  `StateCode` varchar(2) NOT NULL,
  PRIMARY KEY (`State`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `StateUpdates` (
  `ApplicantId` int(11) NOT NULL,
  `State` int(11) NOT NULL,
  PRIMARY KEY (`ApplicantId`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Testimonial` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `UserId` int(20) NOT NULL,
  `Type` varchar(50) DEFAULT NULL,
  `Title` varchar(150) DEFAULT NULL,
  `FileUpload` varchar(500) DEFAULT NULL,
  `ThumbImage` varchar(500) DEFAULT NULL,
  `Description` text NOT NULL,
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Training` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `ApplicantId` int(11) NOT NULL,
  `InterviewDate` date DEFAULT NULL,
  `StartTime` varchar(10) DEFAULT NULL,
  `EndTime` varchar(10) DEFAULT NULL,
  `Duration` varchar(100) DEFAULT NULL,
  `ZoomId` varchar(100) DEFAULT NULL,
  `HostLink` text,
  `JoinLink` text,
  `TrainingStatus` varchar(10) DEFAULT NULL,
  `CancelReason` varchar(255) DEFAULT NULL,
  `DateCreated` datetime DEFAULT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `UserGroup` (
  `Id` int(11) NOT NULL AUTO_INCREMENT,
  `Name` varchar(100) NOT NULL,
  `DateCreated` datetime NOT NULL,
  UNIQUE KEY `Id` (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `Users` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `UserGroupId` int(11) NOT NULL,
  `FirstName` varchar(50) NOT NULL,
  `LastName` varchar(50) NOT NULL,
  `UserName` varchar(50) DEFAULT NULL,
  `Password` varchar(100) NOT NULL,
  `Email` varchar(100) NOT NULL,
  `Phone` varchar(100) NOT NULL,
  `Address` varchar(500) NOT NULL,
  `IsPassUpdated` int(11) NOT NULL DEFAULT '0',
  `DateCreated` datetime NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1 ROW_FORMAT=COMPACT;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `VcplDepartment` (
  `Name` varchar(32) NOT NULL,
  `Designation` varchar(100) DEFAULT NULL,
  `Department` varchar(29) DEFAULT NULL,
  `ReportingManager` varchar(27) DEFAULT NULL,
  `Email` varchar(100) NOT NULL,
  PRIMARY KEY (`Name`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `WhatsAppLog` (
  `Id` int(20) NOT NULL AUTO_INCREMENT,
  `MobileNumber` varchar(20) NOT NULL,
  `TemplateName` varchar(200) NOT NULL,
  `Parameters` text NOT NULL,
  `ResponseData` text NOT NULL,
  `DateCreated` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8 */;
CREATE TABLE `mytable` (
  `Id` int(10) NOT NULL AUTO_INCREMENT,
  `TrainingId` int(10) NOT NULL,
  `MeetingId` varchar(100) NOT NULL,
  `Name` varchar(74) NOT NULL,
  `Email` varchar(39) NOT NULL,
  `Duration` int(11) NOT NULL,
  `Guest` varchar(3) NOT NULL,
  PRIMARY KEY (`Id`)
) ENGINE=InnoDB DEFAULT CHARSET=latin1;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;

