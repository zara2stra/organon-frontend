
var currentTab;
var composeCount = 0;
var clicked;

const characters ='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';

function generateString(length) {
    let result = '';
    const charactersLength = characters.length;
    for ( let i = 0; i < length; i++ ) {
        result += characters.charAt(Math.floor(Math.random() * charactersLength));
    }

    return result;
}

$(function () {
    
    $('#myTab a').on('click', function (e) {
        e.preventDefault();
	
        $(this).tab('show');
        $currentTab = $(this);
    });
    
    menuOptionEvent();
    registerCloseEvent();
    
    //registerIframeOpenWindow();
        
});

function menuOptionEvent(MenuOption) {

    /*
     * This capture when user click on topbar menu options. The reason we introduce the class .menuOption
     * is because some of the options in the top menu are of the clase .nav-link and other are .dropdown-item.
     * .menuOption encompass all of the options regardless.
     *
     */
    $('.menuOption').click( function (e) {

	/*
         * Strippe "MenuOption" to leave the prefix that will be used to create all tab elements.
         */
	tabPrefix = $(this).attr("id").replace('MenuOption','');

	/*
         * If the option is for opening a dashboard then load route /dashboard with iFrame,
         * otherwise load the /job route and append as regular html.
         *
         */
	if ( $(this).hasClass("isDashboard") ) {
	    createTab(tabPrefix,tabPrefix,"job/dashboard?name=" + tabPrefix + "&job=" + jobId.value);
	} else if ($(this).hasClass("isFileBrowser")) {
	    createTab(tabPrefix,tabPrefix,"job/filebrowser" + "?job=" + jobId.value);
	} else if ($(this).hasClass("isStargateTraces")) {
	    createTab(tabPrefix, "Stargate traces", "job/stargate_traces?job=" + jobId.value);
	} else if ($(this).hasClass("isDrStats")) {
	    createTab(tabPrefix, "DR stats", "job/dr_stats?job=" + jobId.value);
	} else {
	    createTab(tabPrefix,tabPrefix,"job/" + tabPrefix + "?job=" + jobId.value);
	}
    });
}

// Dynamically create tab 
function createTab(tabPrefix,title,contentUrl) {

    if (document.getElementById(tabPrefix + "Tab") == null) {

        // Pardon my JS skills
		if (tabPrefix == "cluster" || tabPrefix == "vm" || tabPrefix == "cvm") {
			tabPrefix += generateString(4);
		}
	
        $('.nav-tabs').append('<li class="nav-item"><a class="nav-link text-dark" id="' + tabPrefix+ 'Tab" data-toggle="tab" href="#' + tabPrefix + 'Content"><button class="close closeTab" type="button" >×</button>' + title + '&nbsp;</a></li>');
        $('.tab-content').append('<div class="tab-pane" id="' + tabPrefix + 'Content"></div>');
	
	craeteNewTabAndLoadUrl("", contentUrl, "#" + tabPrefix + "Content");
        showTab(tabPrefix + "Content");
	
	registerCloseEvent();
	registerIframeOpenWindow();
	
    } else {
	showTab(tabPrefix + "Content");
    }
    
};


function registerCloseEvent() {
    $(".closeTab").click(function () {

        var tabContentId = $(this).parent().attr("href");
        /*
         * Function removes first .parent().parent() which is the li element (class nav-link) of the
         * list ul (class nav-tabs). Then removes the div element (class tap-pane) from div hosting 
         * the actual contain (class tab-content), inside this the are the iframes.
         */
        $(this).parent().parent().remove(); 
        $('#myTab a:last').tab('show'); 
        $(tabContentId).remove(); 

    });
}

function showTab(tabId) {
    tab = '#myTab a[href="#' + tabId + '"]';    
    $('#myTab a[href="#' + tabId + '"]').tab('show');
}

function getCurrentTab() {
    return currentTab;
}

function craeteNewTabAndLoadUrl(parms, url, loadDivSelector) {

    $("" + loadDivSelector).load(url, function (response, status, xhr) {
        if (status == "error") {
            var msg = "Sorry but there was an error getting details ! ";
            $("" + loadDivSelector).html(msg + xhr.status + " " + xhr.statusText);
            $("" + loadDivSelector).html("Error loading tab");
        }

	var iframeBody = $(".frameContent");
	
	registerIframeOpenWindow();
    });
}

function getElement(selector) {
    var tabContentId = $currentTab.attr("href");
    return $("" + tabContentId).find("" + selector);

}


function removeCurrentTab() {
    var tabContentId = $currentTab.attr("href");
    $currentTab.parent().remove();
    $('#myTab a:last').tab('show');
    $(tabContentId).remove();
}


function registerIframeLinkClick(grafanaDashboard) {
    grafanaDashboard.contents().find('a').click( function() {
	// Split the URL and get the last element which is the dashboard name, plus http paramenters.
	var newTabID = $(this).attr('href').split("/")[$(this).attr('href').split("/").length - 1 ];
	// Strip http parameters
	newTabID = newTabID.split("?")[0];
	var newTabUrl = encodeURIComponent($(this).attr('href'));
	createTab(newTabID, newTabID, "/dashboard?tab_url=" + newTabUrl);
    });
}

function registerIframeOpenWindow() {

  setTimeout(function () {

      $(document).ready(function(){

	  var iframeBody = $(".frameContent");

	  iframeBody.on('mouseover', function(){
 	      iframeBody.contents().find(".view-mode--kiosk .submenu-controls").css("display","flex");	      
	      var grafanaDashboard = iframeBody.contents().find('.main-view');
	      //console.log(grafanaDashboard.contents().find('a'))
	      registerIframeLinkClick(grafanaDashboard);
	      
	  });
	  
      });

  }, 1000);
    
}
