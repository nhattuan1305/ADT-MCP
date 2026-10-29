# Domain (DOMA) and data element (DTEL) XML

Neither has a text source. `get_source("DOMA" | "DTEL", …)` returns the XML document;
`create_object` / `update_source` take the same document as `source`. Easiest:
read an existing one, change the content part, write it back.

## Domain: smallest document SAP accepts

```xml
<?xml version="1.0" encoding="utf-8"?>
<doma:domain xmlns:doma="http://www.sap.com/dictionary/domain"
             xmlns:adtcore="http://www.sap.com/adt/core"
             adtcore:name="ZDEMO_D" adtcore:type="DOMA/DD"
             adtcore:description="Demo status">
  <doma:content>
    <doma:typeInformation>
      <doma:datatype>CHAR</doma:datatype>
      <doma:length>3</doma:length>
      <doma:decimals>0</doma:decimals>
    </doma:typeInformation>
    <doma:outputInformation>
      <doma:length>3</doma:length>
      <doma:conversionExit>ALPHA</doma:conversionExit>
      <doma:signExists>false</doma:signExists>
      <doma:lowercase>false</doma:lowercase>
    </doma:outputInformation>
    <doma:valueInformation>
      <doma:valueTableRef adtcore:name="ZDEMO_TAB" adtcore:type="TABL/DT"
                          adtcore:uri="/sap/bc/adt/ddic/tables/zdemo_tab"/>
      <doma:fixValues>
        <doma:fixValue><doma:low>NEW</doma:low><doma:text>New</doma:text></doma:fixValue>
        <doma:fixValue><doma:low>A01</doma:low><doma:high>A99</doma:high>
                       <doma:text>Range A</doma:text></doma:fixValue>
      </doma:fixValues>
    </doma:valueInformation>
  </doma:content>
</doma:domain>
```

Tried on a test tenant: CHAR with ALPHA, lowercase, DEC 15,2 with sign,
single and range fixed values, a value table.

## Domain rules

- `adtcore:description` is required (else HTTP 400 "no description").
- Keep the element order above. Inside `valueInformation`, `fixValues` is
  required (empty `<doma:fixValues/>` when there are none); `valueTableRef`
  is optional.
- Optional elements may be left out; SAP fills them (zero-padded lengths,
  `style` 00, `position` per fixed value, `ampmFormat` false).
- Fixed-value texts are saved in `adtcore:masterLanguage`. Without it SAP
  drops them silently; the tool adds the system's language when it is missing.
- Each write replaces the whole domain: a fixed value left out is deleted.
- SAP's checks come back as warnings, e.g. an output length shorter than
  needed, or a domain that is not the key domain of its value table.

## Data element

Stricter than a domain: every element below is required, in this order.

```xml
<?xml version="1.0" encoding="utf-8"?>
<blue:wbobj xmlns:blue="http://www.sap.com/wbobj/dictionary/dtel"
            xmlns:adtcore="http://www.sap.com/adt/core"
            adtcore:name="ZDEMO_STATUS" adtcore:type="DTEL/DE"
            adtcore:description="Demo status">
  <dtel:dataElement xmlns:dtel="http://www.sap.com/adt/dictionary/dataelements">
    <dtel:typeKind>domain</dtel:typeKind>
    <dtel:typeName>ZDEMO_D</dtel:typeName>
    <dtel:dataType/>
    <dtel:dataTypeLength>0</dtel:dataTypeLength>
    <dtel:dataTypeDecimals>0</dtel:dataTypeDecimals>
    <dtel:shortFieldLabel>Status</dtel:shortFieldLabel>
    <dtel:shortFieldLength>10</dtel:shortFieldLength>
    <dtel:shortFieldMaxLength>10</dtel:shortFieldMaxLength>
    <dtel:mediumFieldLabel>Status</dtel:mediumFieldLabel>
    <dtel:mediumFieldLength>20</dtel:mediumFieldLength>
    <dtel:mediumFieldMaxLength>20</dtel:mediumFieldMaxLength>
    <dtel:longFieldLabel>Order status</dtel:longFieldLabel>
    <dtel:longFieldLength>40</dtel:longFieldLength>
    <dtel:longFieldMaxLength>40</dtel:longFieldMaxLength>
    <dtel:headingFieldLabel>Status</dtel:headingFieldLabel>
    <dtel:headingFieldLength>55</dtel:headingFieldLength>
    <dtel:headingFieldMaxLength>55</dtel:headingFieldMaxLength>
    <dtel:searchHelp/>
    <dtel:searchHelpParameter/>
    <dtel:setGetParameter/>
    <dtel:defaultComponentName/>
    <dtel:deactivateInputHistory>false</dtel:deactivateInputHistory>
    <dtel:changeDocument>false</dtel:changeDocument>
    <dtel:leftToRightDirection>false</dtel:leftToRightDirection>
    <dtel:deactivateBIDIFiltering>false</dtel:deactivateBIDIFiltering>
  </dtel:dataElement>
</blue:wbobj>
```

- With a domain: `typeKind` `domain`, `typeName` = the domain; SAP fills
  `dataType` and the length from it.
- Built-in type: `typeKind` `predefinedAbapType`, empty `typeName`,
  `dataType` (CHAR, NUMC, DEC…) and `dataTypeLength` / `dataTypeDecimals`.
- A missing element gives HTTP 400 "element … expected" (`…が求められました`).
- `adtcore:description` is required; labels are texts, saved like domain
  fixed-value texts (the tool adds `masterLanguage`).

Tried on a test tenant: a data element on a Z domain and one on CHAR 20, both
with four labels.
